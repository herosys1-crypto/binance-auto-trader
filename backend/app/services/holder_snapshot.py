"""🐋 Fix 604 (2026-12-30 사장님 「알트코인 상위 지갑도 지금부터 매일 저장해줘」) — 이더리움 계열 종목의 상위 100개 지갑을 하루 한 번 파일로 저장.

- 매매 판단에 쓰지 않는다(읽는 곳 없음). 몇 달 쌓인 뒤 「지갑 움직임이 다음 수익을 알려 주나」를 시험하려고 모은다.
- 종목 → 코인 주소: CoinGecko 의 바이낸스 선물 목록에 적힌 coin_id 로만 잇는다(티커가 같은 다른 코인을 피한다). 날마다 주소를 함께 저장한다.
- 지갑: Ethplorer 공개 키(freekey). 공식 한도(2026-12-30 확인) = 초당 2 · 분당 20 · 시간당 100 · 하루 1,000 · 주 3,000회. 하루 약 250종목(주 1,750)이라 들어간다.
  → 4초 간격 · 10분마다 15종목(시간당 90) · 최근 1시간 부른 시각을 파일에 남겨 90회를 넘지 않는다(재시작해도 이어진다). 매일 11:00 KST 부터 약 2시간 50분.
- 못 받은 종목은 까닭이 무엇이든 줄 뒤로 돌려 그날 안에 다시 받는다(「토큰 아님」 답과 이상한 답 3번만 그날 건너뜀). 받는 즉시 한 종목씩 저장한다. 날이 바뀌면 받은 만큼 남긴다.
- "complete" 는 모든 종목을 받았을 때만 true.
- 저장: backend/var/holders/YYYY-MM-DD.json.gz (UTC 날짜) = {"day", "complete", "tokens": {종목: {"id", "contract", "at", "holders": [[주소, 잔량(정수 문자열), 비율%], …]}}, "missed": {종목: 까닭}}
- 한계: BSC·솔라나·자체 체인 코인은 없다 · 거래소·잠금 계약 지갑도 섞여 있다(분석할 때 나눈다).
끄기 = 설정 holder_snapshot_enabled = 0.
"""
from __future__ import annotations

import gzip
import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timezone

import requests

logger = logging.getLogger(__name__)
DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "var", "holders")
SETTING_KEY = "holder_snapshot_enabled"
START_HOUR_UTC = 2           # 11:00 KST — 일봉 마감·묶음 주문 시간을 피한다 (Claude가 정함)
BATCH, GAP, TOP, HOUR_MAX, MAX_SEC = 15, 4.0, 100, 90, 450       # MAX_SEC = 한 차례 상한(작업 주기 10분보다 짧게)
ODD_MAX = 3                  # 이상한 답이 이만큼이면 그날은 건너뛴다 (Claude가 정함)
MAX_BYTES = 30_000_000       # 가장 큰 답(코인 목록)이 약 4 MB
GET_SEC = 40                 # 한 번 부르는 데 드는 전체 시간 상한
UA = {"User-Agent": "holder-snapshot/1.0"}
CG = "https://api.coingecko.com/api/v3/"


class Busy(Exception):
    """한도·장애·차단 — 이번 차례는 멈추고 다음에."""


class Odd(Exception):
    """이 종목의 답이 이상함 — 줄 뒤로 돌리고 다음 종목으로."""


class Gone(Exception):
    """토큰이 아니라는 확실한 답 — 다시 묻지 않는다."""


_stuck: list[threading.Thread] = []            # 40초를 넘겨 버려 둔 조회 — 끝나기 전에는 새로 부르지 않는다(많아야 하나)


def _get(url: str, **params):
    if _stuck and _stuck[0].is_alive():
        raise Busy("앞선 조회가 아직 안 끝남")
    _stuck.clear()
    box: list = []

    def call():
        try:
            end, buf = time.monotonic() + GET_SEC, bytearray()
            with requests.get(url, params=params, headers=UA, timeout=25, stream=True, allow_redirects=False) as r:
                for c in r.iter_content(8192):                            # 끝없이 오는 답: 크기·시간을 넘으면 스스로 끊는다
                    buf += c
                    if len(buf) > MAX_BYTES or time.monotonic() > end:
                        raise ValueError("답이 너무 크거나 느림")
                box.append((r.status_code, json.loads(buf)))
        except Exception as e:                                            # noqa: BLE001 — 연결 끊김·JSON 아님 = 모두 다음에 다시
            box.append((type(e).__name__, None))
    t = threading.Thread(target=call, daemon=True, name="holder-get")     # timeout=25 는 「조금씩 계속 오는 답」을 못 끊는다 → 전체 시간을 따로 잰다
    t.start()
    t.join(GET_SEC)
    if t.is_alive():
        _stuck.append(t)
    code, d = box[0] if box else (f"{GET_SEC}초 넘음", None)
    if code == 200 or (code in (400, 404) and isinstance(d, dict) and isinstance(d.get("error"), dict)):
        return d
    raise Busy(f"HTTP {code}" if isinstance(code, int) else code)


def fetch_map(get=_get) -> dict[str, dict]:
    """{종목: {"id", "contract"}} — 바이낸스 USDT 무기한 가운데 이더리움 주소가 있는 코인."""
    t = get(CG + "derivatives/exchanges/binance_futures", include_tickers="unexpired")
    c = get(CG + "coins/list", include_platform="true")
    out = {}
    try:
        coins = {x["id"]: (x.get("platforms") or {}) for x in c}
        for x in t["tickers"]:
            s, i = str(x.get("symbol") or ""), x.get("coin_id")
            a = str(coins.get(i, {}).get("ethereum") or "").lower()
            if s.endswith("USDT") and x.get("contract_type") == "perpetual" and re.fullmatch(r"0x[0-9a-f]{40}", a):
                out[s] = {"id": i, "contract": a}
    except (KeyError, TypeError, AttributeError) as e:
        raise Busy(f"종목 목록 모양이 다름: {type(e).__name__}") from None
    if len(out) < 50:
        raise Busy(f"종목 목록이 {len(out)}개뿐")
    return out


def _share(x) -> float:
    v = -1.0 if isinstance(x, bool) else float(x)
    if not 0 <= v <= 100.01:
        raise ValueError("비율")
    return v


def fetch_holders(contract: str, get=_get) -> list[list]:
    d = get(f"https://api.ethplorer.io/getTopTokenHolders/{contract}", apiKey="freekey", limit=TOP)
    try:
        if "error" in d:
            if d["error"].get("code") == 150:
                raise Gone("토큰 아님")
            raise Busy(str(d["error"].get("message"))[:80])
        out = []
        for h in d["holders"]:
            raw = h["rawBalance"]                                         # balance(소수)는 큰 수가 이미 깎였다 — 대신 쓰지 않는다
            if not (isinstance(raw, str) and re.fullmatch(r"[0-9]{1,78}", raw)):
                raise Odd("정확한 잔량 없음")
            if not re.fullmatch(r"0x[0-9a-fA-F]{40}", h["address"]):
                raise Odd("지갑 주소 모양이 다름")
            out.append([h["address"].lower(), raw, _share(h["share"])])
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError) as e:
        raise Odd(f"답 모양이 다름: {type(e).__name__}") from None
    if not out:
        raise Odd("지갑 없음")
    return out


def _write(path: str, obj, *, gz: bool = False) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()
    with open(tmp, "wb") as f:
        f.write(gzip.compress(raw) if gz else raw)
    os.replace(tmp, path)


def _read(path: str):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):                               # 그 밖의 읽기 실패는 위로 — 멀쩡한 파일을 깨진 것으로 보고 지우지 않게
        return None


def _part(path: str, day: str) -> dict | None:
    """받던 파일 — 모양이 맞을 때만."""
    st = _read(path)
    ok = isinstance(st, dict) and st.get("day") == day and all(isinstance(st.get(k), dict) for k in ("map", "tokens", "missed", "tries")) and st["map"]
    return st if ok and {*st["tokens"], *st["missed"]} <= set(st["map"]) else None


def _finish(st: dict, part: str) -> str:
    """받던 것을 완성본으로 바꾼다. 못 받은 종목이 하나라도 있으면 complete = false."""
    missed = {s: st["missed"].get(s, "그날 안에 못 받음") for s in st["map"] if s not in st["tokens"]}
    _write(os.path.join(DIR, st["day"] + ".json.gz"), {"day": st["day"], "complete": not missed, "tokens": st["tokens"], "missed": missed}, gz=True)
    os.remove(part)
    text = f"{st['day']} {'일부만' if missed else '끝'} {len(st['tokens'])}종목 · 못 받음 {len(missed)}"
    logger.info("[Fix604] 상위 지갑 저장 %s", text)
    return text


def _close_old(day: str) -> None:
    """남아 있는 받던 파일 정리 — 완성본이 있으면 지우기만, 지난날 것이면 받은 만큼 남긴다."""
    for n in sorted(os.listdir(DIR)) if os.path.isdir(DIR) else []:
        if not re.fullmatch(r"\d{4}-\d\d-\d\d\.part\.json", n) or n[:10] > day:
            continue
        part, done = os.path.join(DIR, n), os.path.exists(os.path.join(DIR, n[:10] + ".json.gz"))
        if n[:10] == day and not done:
            continue
        st = None if done else _part(part, n[:10])
        if st and st["tokens"]:
            _finish(st, part)
        else:
            os.remove(part)


def step(now: datetime | None = None, *, get=_get, sleep=time.sleep, clock=time.time, mono=time.monotonic, batch: int = BATCH) -> str:
    """한 차례(최대 batch 종목 · MAX_SEC 초). 돌려주는 말 = 지금 상태."""
    began = mono()                                                        # 시계가 바뀌어도 흔들리지 않는 경과 시간(종목 목록 받는 시간 포함)
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    day = now.strftime("%Y-%m-%d")
    final, part, rate = (os.path.join(DIR, x) for x in (day + ".json.gz", day + ".part.json", "rate.json"))
    _close_old(day)
    if os.path.exists(final):
        return "오늘 것 있음"
    if now.hour < START_HOUR_UTC:
        return "아직 시간 아님"
    st = _part(part, day)
    if st is None:
        st = {"day": day, "map": fetch_map(get), "tokens": {}, "missed": {}, "tries": {}}
        _write(part, st)
    t0, old = clock(), _read(rate)
    calls = [t for t in (old if isinstance(old, list) else []) if isinstance(t, (int, float)) and t0 - 3600 < t < t0 + 3600]   # 조금 앞선 시각도 센다(시계가 뒤로 갔다 돌아와도 안 잊게). 한 시간 넘게 앞선 것은 틀린 시계의 기록이라 버린다
    todo = sorted((s for s in st["map"] if s not in st["tokens"] and s not in st["missed"]), key=lambda s: (st["tries"].get(s, 0), s))
    why = ""
    for s in todo[:batch]:
        if len(calls) >= HOUR_MAX or mono() - began > MAX_SEC:
            why = "시간당 한도" if len(calls) >= HOUR_MAX else "한 차례 시간"
            break
        calls.append(clock())
        _write(rate, calls)                                               # 부르기 전에 남긴다 — 도중에 꺼져도 센다
        m = st["map"][s]
        try:
            st["tokens"][s] = {**m, "at": int(clock()), "holders": fetch_holders(m["contract"], get)}
        except Gone as e:
            st["missed"][s] = str(e)
        except (Busy, Odd) as e:
            why = str(e)
            st["tries"][s] = st["tries"].get(s, 0) + 1
            if isinstance(e, Busy):
                _write(part, st)
                break
            odd = st.setdefault("odd", {})
            odd[s] = odd.get(s, 0) + 1
            if odd[s] >= ODD_MAX:                                         # 늘 비어 오는 종목을 하루 종일 되묻지 않는다(하루 1,000회 한도)
                st["missed"][s] = why
        _write(part, st)
        sleep(GAP)
    if len(st["map"]) > len(st["tokens"]) + len(st["missed"]) or not st["tokens"]:
        return f"{day} 받는 중 {len(st['tokens'])}/{len(st['map'])}" + (f" — {why}" if why else "")
    return _finish(st, part)


def run_holder_snapshot_once() -> None:
    from app.core.database import SessionLocal
    from app.services.system_settings_service import SystemSettingsService
    try:
        with SessionLocal() as db:
            v = SystemSettingsService(db).get(SETTING_KEY)
        if v is not None and str(v).strip().lower() in ("0", "off", "false"):
            return
        logger.info("[Fix604] %s", step())
    except Busy as e:
        logger.warning("[Fix604] 다음 차례에 다시: %s", e)
    except Exception:                                                     # noqa: BLE001 — 참고용 작업이다. 다른 작업에 번지지 않게
        logger.exception("[Fix604] 이번 차례 실패 — 다음 차례에 다시")
