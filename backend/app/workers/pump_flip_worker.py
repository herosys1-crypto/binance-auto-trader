"""급등 정점 SHORT · 돌파 LONG 그림자 워커 (D-148 · 2026-12-01). 주문 없음 — 가상 기록만.

15분마다(15분봉 마감 1분 뒤):
  1. 모드 `pumpflip_mode` (off | shadow, 기본 shadow). on 은 없다 — 실주문은 그림자 판정 뒤 사장님 결정으로 따로 만든다.
  2. IP 차단 중이면 나가기 전에 끊는다(외부 API 표준 A6) — 종목마다 요청 전에 다시 본다.
  3. 24h 티커 1회(무게 40) → 24h +30% 이상 또는 고가/저가 1.5배 이상 종목을 3일 무장. 티커가 실패해도 이미 상태가 있는 종목은 계속 판정.
  4. 상태(WATCH·포지션)가 있는 종목은 전부, 무장만 된 IDLE 종목은 돌아가며 IDLE_CAP 개(평소엔 전부).
     새 4H 마감·15분봉을 **시간순으로 섞어** 처리 — 정지 뒤 밀린 봉도 순서대로(15분봉은 최대 15일치).
  5. 사건 → pump_flip_trades 행(유니크 = 종목·방향·진입 시각) · 텔레그램 한 줄(`pumpflip_telegram`).
판정은 전부 app/services/pump_flip.py (순수 함수). 상태 = Redis `pumpflip:state:{sym}` (15일).
병렬 실행은 scheduler 의 guarded_job 분산 잠금 + max_instances=1 로 막는다.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.database import SessionLocal
from app.core.redis_client import get_redis_client
from app.services import pump_flip as PF

logger = logging.getLogger(__name__)
H4 = 4 * 3_600_000
M15 = 15 * 60_000
ARM_TTL = 3 * 86_400
STATE_TTL = 15 * 86_400
IDLE_CAP = 150          # 무장 IDLE 종목은 새 4H 마감 때만 봉을 받는다(종목당 4시간에 무게 2) — 사실상 전부
ARM_CHG_PCT = 30.0
ARM_RANGE = 1.5
BARS_4H = 200            # 연구 자료와 같은 지표 길이
MAX_15M = 1440           # 15일


class Banned(Exception):
    """IP 차단 — 이번 회차 전체를 멈춘다."""


def _k_state(sym: str) -> str: return f"pumpflip:state:{sym}"
def _k_arm(sym: str) -> str: return f"pumpflip:arm:{sym}"


def _now_ms() -> int:
    return int(datetime.now(timezone.utc).timestamp() * 1000)


def _dt(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, timezone.utc)


def _rows_to_bars(rows: list, iv_ms: int, now_ms: int) -> list[dict]:
    """거래소 kline 행 → 마감된 봉만 (진행 중 봉 제외), 시각 오름차순·중복 제거."""
    out: dict[int, dict] = {}
    for r in rows or []:
        t = int(r[0])
        if t + iv_ms > now_ms:
            continue
        out[t] = {"t": t, "o": float(r[1]), "h": float(r[2]), "l": float(r[3]), "c": float(r[4])}
    return [out[t] for t in sorted(out)]


def _contiguous(bars: list[dict], iv_ms: int) -> bool:
    return all(bars[k]["t"] - bars[k - 1]["t"] == iv_ms for k in range(1, len(bars)))


def _setting(db, key: str, default: str) -> str:
    from app.services.system_settings_service import SystemSettingsService
    v = SystemSettingsService(db).get(key)
    return default if v in (None, "") else str(v).strip()


def _params(db) -> PF.Params:
    raw = _setting(db, "pumpflip_params", "")
    try:
        d = json.loads(raw) if raw else None
    except ValueError:
        d = None
    return PF.Params.from_dict(d if isinstance(d, dict) else None)


def _armed_from_tickers(tickers: list) -> list[str]:
    out = []
    for t in tickers or []:
        sym = str(t.get("symbol", ""))
        if not sym.endswith("USDT"):
            continue
        try:
            chg = float(t.get("priceChangePercent") or 0)
            hi, lo = float(t.get("highPrice") or 0), float(t.get("lowPrice") or 0)
        except (TypeError, ValueError):
            continue
        if chg >= ARM_CHG_PCT or (lo > 0 and hi / lo >= ARM_RANGE):
            out.append(sym)
    return out


def _last_price(bc, sym: str) -> float | None:
    """주문 직전 현재가(공개 시세 · 무게 1). 실패면 None → 실주문 안 함."""
    try:
        t = bc.get_24hr_ticker(symbol=sym)
        if isinstance(t, list):
            t = t[0] if t else None
        v = float((t or {}).get("lastPrice") or 0)
        return v if v > 0 else None
    except Exception:  # noqa: BLE001
        return None


def process_symbol(sym: str, st: dict, fetch, now_ms: int, p: PF.Params) -> tuple[dict, list[dict]]:
    """한 종목 처리 (네트워크는 fetch(sym, interval, limit, start_ms) 만). 4H 마감과 15분봉을 시간순으로 섞어 넣는다."""
    events: list[dict] = []
    st = dict(st)
    last4 = int(st.pop("last4", 0) or 0)        # 판정 함수는 이 두 키를 모른다 — 워커가 따로 들고 다닌다
    last15 = int(st.pop("last15", 0) or 0)

    def done(s: dict) -> tuple[dict, list[dict]]:
        s = dict(s)
        s["last4"], s["last15"] = last4, last15
        return s, events

    in_pos = st.get("mode") in ("SHORT", "LONG")
    cur4 = now_ms // H4 * H4
    new4 = last4 < cur4 - H4
    b4: list[dict] = []
    todo4: list[int] = []
    if new4:
        bars4 = _rows_to_bars(fetch(sym, "4h", BARS_4H, None), H4, now_ms)
        if bars4 and bars4[-1]["t"] == cur4 - H4:     # 최신 마감 봉이 와야 판정 (과거 빈 봉은 거래소에 없는 것 — 기다려도 안 온다)
            if not _contiguous(bars4, H4):
                logger.info("[pumpflip] %s 4H 봉 사이 빈 곳 — 있는 봉으로 판정", sym)
            b4 = PF.indicators(bars4)
            if last4 == 0:
                todo4 = [len(b4) - 1]           # 처음 본 종목은 마지막 마감 봉 하나만
            else:
                todo4 = [i for i, b in enumerate(b4) if b["t"] > last4]
        # 묵은·끊긴 응답이면 4H 판정은 다음 회차에(커서 그대로)
    need15 = in_pos or (len(todo4) > 1 and st.get("mode") == "WATCH")
    b15: list[dict] = []
    if need15:
        start = last15 + M15 if last15 else (b4[todo4[0]]["t"] if todo4 else now_ms - 20 * M15)
        start = max(start, now_ms - MAX_15M * M15)
        limit = min(1500, max(2, (now_ms - start) // M15 + 2))
        b15 = [b for b in _rows_to_bars(fetch(sym, "15m", int(limit), int(start)), M15, now_ms) if b["t"] > last15]
        # start_time 으로 받은 응답의 빈 곳은 거래소에 봉이 없는 것(점검·거래 없음) — 기다려도 안 온다.
        # 커서를 멈추면 청산 판정이 최대 15일 멈추므로(Gemini 심판) 있는 봉으로 진행하고 기록만 남긴다.
        if b15 and (not _contiguous(b15, M15) or (last15 and b15[0]["t"] != last15 + M15)):
            logger.info("[pumpflip] %s 15분봉 빈 곳 — 있는 봉으로 청산 판정", sym)

    j = 0
    def run15(until: int | None) -> None:
        nonlocal j, st, last15
        while j < len(b15) and (until is None or b15[j]["t"] + M15 <= until):
            if st.get("mode") in ("SHORT", "LONG"):
                st, ev = PF.on_15m_bar(st, b15[j], p)
                events.extend(ev)
            last15 = b15[j]["t"]
            j += 1

    for i in todo4:
        close_t = b4[i]["t"] + H4
        run15(close_t)                          # 이 4H 봉 마감까지의 15분봉 청산 먼저
        st, ev = PF.on_4h_close(st, b4[:i + 1], p)
        events.extend(ev)
        if any(e["type"] == "open" for e in ev):
            last15 = max(last15, int(st["entry_t"]) - M15)
            while j < len(b15) and b15[j]["t"] <= last15:
                j += 1
        last4 = b4[i]["t"]
    run15(None)
    return done(st)


def _record(db, sym: str, ev: dict, mode: str) -> str | None:
    """사건 하나를 표에 반영하고 텔레그램 한 줄을 돌려준다(이미 있으면 None)."""
    from app.models.pump_flip_trade import PumpFlipTrade
    if ev["type"] == "open":
        row = PumpFlipTrade(mode=mode, symbol=sym, side=ev["side"], signal_ts=int(ev.get("sig_t") or ev["t"]),
                            entry_ts=int(ev["t"]), entry_price=Decimal(str(ev["price"])), sl_price=Decimal(str(ev["sl"])),
                            tp_price=Decimal(str(ev["tp"])), hi7=Decimal(str(ev["hi7"])) if ev.get("hi7") else None,
                            prior_pump=ev.get("prior"), status="OPEN", opened_at=_dt(int(ev["t"])))
        try:
            with db.begin_nested():
                db.add(row)
        except IntegrityError:
            return None
        return (f"🧪[그림자] {'🔴 SHORT' if ev['side'] == 'SHORT' else '🟢 LONG'} {sym} 진입 {ev['price']:.6g} · "
                f"손절 {ev['sl']:.6g} · 익절 {ev['tp']:.6g}")
    if ev["type"] == "close":
        row = db.execute(select(PumpFlipTrade).where(
            PumpFlipTrade.symbol == sym, PumpFlipTrade.side == ev["side"], PumpFlipTrade.entry_ts == ev["entry_t"],
            PumpFlipTrade.status == "OPEN")).scalar_one_or_none()
        if row is None:
            return None
        row.status, row.exit_price, row.exit_reason = "CLOSED", Decimal(str(ev["price"])), ev["why"]
        row.roi_pct, row.closed_at = Decimal(str(ev["roi"])), _dt(int(ev["t"]))
        return f"🧪[그림자] {ev['side']} {sym} {ev['why']} {ev['price']:.6g} · 증거금 대비 {ev['roi']:+.1f}%"
    return None


def run_pump_flip_once() -> dict:
    stat = {"mode": None, "armed": 0, "active": 0, "events": 0, "skipped": None}
    r = get_redis_client()
    with SessionLocal() as db:
        mode = _setting(db, "pumpflip_mode", "shadow").lower()
        stat["mode"] = mode
        # 🧪 Fix 501: 기한(10일) 지난 실주문 포지션 정리는 모드와 관계없이 먼저 (켰다 끈 뒤 남은 것도)
        from app.services import pump_flip_live as PL
        try:
            stat["expired_live"] = PL.expire_once(db)
        except Exception as e:  # noqa: BLE001
            logger.warning("[pumpflip] 기한 정리 실패: %s", e)
        if mode not in ("shadow", "on"):
            return stat
        live = PL.live_params(db) if mode == "on" else {"ok": False, "why": "그림자"}
        stat["live"] = live.get("why") or "준비됨"
        from app.integrations.binance.client import BinanceClient, get_ip_ban_remaining_sec
        if get_ip_ban_remaining_sec() > 0:
            stat["skipped"] = "ip_ban"
            return stat
        bc = BinanceClient(api_key="", api_secret="", is_testnet=False)   # 공개 시세만 — 키 없음(서명 요청 안 함)
        p = _params(db)
        tg = _setting(db, "pumpflip_telegram", "1").lower() not in ("0", "false", "off")
        now = _now_ms()
        try:
            tickers = bc.get_24hr_ticker()
            for sym in _armed_from_tickers(tickers if isinstance(tickers, list) else []):
                r.setex(_k_arm(sym), ARM_TTL, "1")
        except Exception as e:                  # noqa: BLE001 — 새 무장만 건너뛰고 기존 상태 종목은 계속
            stat["skipped"] = f"ticker:{type(e).__name__}"
        dec = lambda k: k.decode() if isinstance(k, bytes) else k
        armed = {dec(k).split(":", 2)[2] for k in r.scan_iter("pumpflip:arm:*")}
        stated = {dec(k).split(":", 2)[2] for k in r.scan_iter("pumpflip:state:*")}

        def _load(sym):
            raw = r.get(_k_state(sym))
            try:
                return json.loads(raw) if raw else PF.new_state()
            except ValueError:
                return PF.new_state()
        loaded = {s: _load(s) for s in armed | stated}
        busy = sorted(s for s, v in loaded.items() if v.get("mode", "IDLE") != "IDLE")
        idle = sorted(s for s, v in loaded.items() if v.get("mode", "IDLE") == "IDLE" and s in armed)
        rot = int(r.incr("pumpflip:rot") or 0) if idle else 0
        if idle:
            k = (rot * IDLE_CAP) % len(idle)
            idle = (idle[k:] + idle[:k])[:IDLE_CAP]
        order = busy + idle
        stat["armed"], stat["active"] = len(armed), len(order)

        def fetch(sym, interval, limit, start_ms):
            if get_ip_ban_remaining_sec() > 0:
                raise Banned()
            if start_ms:
                return bc.get_klines(symbol=sym, interval=interval, limit=limit, start_time=start_ms) or []
            return bc.get_klines(symbol=sym, interval=interval, limit=limit) or []

        lines = []
        for sym in order:
            st0 = loaded[sym]
            try:
                st, evs = process_symbol(sym, st0, fetch, now, p)
            except Banned:
                stat["skipped"] = "ip_ban_mid"
                break
            except Exception as e:              # noqa: BLE001 — 한 종목 실패는 상태를 바꾸지 않는다
                logger.warning("[pumpflip] %s 건너뜀: %s", sym, e)
                continue
            for ev in evs:
                if ev["type"] == "signal":                  # 신호만 난 것도 남긴다(검증용 · 최근 500개)
                    r.lpush("pumpflip:signals", json.dumps({"sym": sym, **ev}))
                    r.ltrim("pumpflip:signals", 0, 499)
                line = _record(db, sym, ev, "shadow")         # 그림자 기록은 늘 (판정 기준과 같은 숫자)
                if ev["type"] == "open" and live.get("ok") and 0 <= now - int(ev["t"]) <= 2 * M15:
                    # 💰 Fix 501 실주문: 방금 마감한 4H 봉의 진입만(밀린 옛 사건·미래 시각 사건은 쫓지 않는다)
                    ok, why = PL.open_live(db, sym, ev, live, price_now=_last_price(bc, sym))
                    lines.append(f"💰 실주문 {sym} {ev['side']} — {'진입 ' + why if ok else '안 함: ' + why}")
                if line:
                    lines.append(line)
                stat["events"] += 1
            db.commit()                          # 기록 먼저 — 상태 저장이 실패해도 다음 회차 재처리는 유니크·OPEN 조건으로 무해
            r.setex(_k_state(sym), STATE_TTL, json.dumps(st))
        if tg and lines:
            try:
                from app.services.notification_service import NotificationService
                NotificationService(db).send_system_alert(title="🧪 급등 정점 SHORT·돌파 LONG (그림자)", body="\n".join(lines))
                db.commit()
            except Exception as e:              # noqa: BLE001
                logger.warning("[pumpflip] 텔레그램 실패: %s", e)
    r.setex("pumpflip:last", 3 * 86_400, json.dumps({"at": _now_ms(), **stat}))
    return stat
