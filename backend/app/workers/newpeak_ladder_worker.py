"""🧪 Fix 598 새 최고점 사다리 SHORT — 그림자 워커 (2026-12-27 사장님). 판정 = services/newpeak_ladder.py(순수 함수).

🚫 주문 없음 — pump_flip_trades 가상 행(mode npk1~npk4 = 단계)과 텔레그램 요약만. 설정이 "on" 이어도 그림자. 실주문·인스턴스 코드를 부르지 않는다.
15분마다(:07 :22 :37 :52) 깨어난다. 새 4시간봉이 마감될 때마다 한 바퀴:
  ① 첫 신호: 24시간 거래대금이 큰 코인에서 찾아 **모두** 1단계를 연다(실제 한도 3종목은 판정 때 계산). SCAN_LATE 안에 못 보면 그 봉은 버린다.
  ② 진행 중인 순환: 한 번에 PER_RUN 개씩 나눠 첫 진입부터 1시간봉으로 다시 계산해 행을 맞춘다. 순환마다 한 커밋. 늦게 처리해도 진입·청산 시각과 가격은 같다.
한 순환 = (종목, signal_ts). signal_ts = 첫 신호 4시간봉 시작 · hi7 = 그때 최고가(다시 계산하는 데 쓴다) · sl/tp = 평단 기준 지금 값 · roi_pct = 1배 순수익 %(펀딩 제외).
설정: newpeak_ladder_mode(기본 shadow · off = 새 순환도 기존 기록도 멈춤) · newpeak_ladder_telegram(기본 1).
텔레그램은 3·4단계 진입과 3단계 이상 간 순환의 끝만(하루 신호가 9개쯤이라). 연구와 다른 점: 익절가 계산에 펀딩을 넣지 않는다.
"""
from __future__ import annotations

import json
import logging
from decimal import Decimal

from app.core.database import SessionLocal
from app.core.redis_client import get_redis_client
from app.services import newpeak_ladder as L
from app.services.prepump_long import is_coin
from app.workers import pump_flip_worker as W

logger = logging.getLogger(__name__)
S_MODE, S_TG = "newpeak_ladder_mode", "newpeak_ladder_telegram"
SCAN_KEY, PROG_KEY, LAST_KEY = "npk:scan", "npk:prog", "npk:last"
PRE_QV = 8_000_000.0        # 1천만 달러 조건을 고르려고 먼저 추리는 선 (24시간 창이 몇 분 어긋나는 몫)
SCAN_LATE = 110 * 60_000    # 봉 마감 뒤 이만큼 지나면 그 봉의 신호는 버린다
FAIL_MAX = 0.05
PAGE = 1000                 # 1시간봉 한 번에 받는 최대(무게 5) — 필요한 만큼만 받는다
PER_RUN = 80                # 한 번에 다시 계산하는 순환 수 (Claude가 정함 — 무게 약 200~400)
MAX_TRY = 4                 # 한 바퀴에서 이만큼 실패한 순환은 다음 4시간봉으로 미룬다
TG_STAGE = 3
MAX_PAGES = 12              # 순환 하나 ≈ 500일까지


def _f(x) -> float:
    return float(x)


def _bars(raw: list, iv: int, now: int, partial: bool = False) -> list[dict]:
    """마감된 봉 + (partial 이면) 진행 중인 봉의 시가만."""
    out = {}
    for x in raw or []:
        try:
            t = int(x[0])
            if t + iv <= now:
                out[t] = {"t": t, "o": _f(x[1]), "h": _f(x[2]), "l": _f(x[3]), "c": _f(x[4]), "qv": _f(x[7])}
            elif partial and t <= now:
                out[t] = {"t": t, "o": _f(x[1])}
        except (TypeError, ValueError, IndexError):
            continue
    return [out[t] for t in sorted(out)]


def fetch_1h(bc, symbol: str, start: int, now: int) -> list[dict]:
    raw: list = []
    at = start
    for _ in range(MAX_PAGES):
        lim = min(PAGE, max(1, (now - at) // L.H1 + 2))
        got = bc.get_klines(symbol=symbol, interval="1h", limit=lim, start_time=at) or []
        raw += got
        if len(got) < PAGE:
            return _bars(raw, L.H1, now, partial=True)
        at = int(got[-1][0]) + L.H1
    raise RuntimeError("too_many_pages")


def _cycles(db, symbol: str | None = None) -> dict[tuple[str, int], list]:
    """끝나지 않은 순환 → 단계 순 행. symbol 을 주면 그 종목만."""
    from sqlalchemy import select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    by: dict[tuple[str, int], list] = {}
    q = select(Row).where(Row.mode.in_(L.MODES)).order_by(Row.id)
    for r in db.execute(q if symbol is None else q.where(Row.symbol == symbol)).scalars():
        by.setdefault((r.symbol, int(r.signal_ts)), []).append(r)
    out = {}
    for k, rows in by.items():
        rows.sort(key=lambda r: r.mode)
        if not L.is_over([(int(r.mode[3:]), r.status, r.exit_reason) for r in rows]):
            out[k] = rows
    return out


def _new_row(symbol: str, sig_t: int, ref: float, leg: dict, stop, tp):
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    e = leg["entry"]
    return Row(mode=L.MODES[leg["stage"] - 1], symbol=symbol, side="SHORT", signal_ts=sig_t, entry_ts=leg["entry_t"], entry_price=Decimal(str(e)),
               sl_price=Decimal(str(stop if stop else e * (1 + L.SL))), tp_price=Decimal(str(tp if tp else e * (1 - L.TP_MIN))), hi7=Decimal(str(ref)),
               status="OPEN", opened_at=W._dt(leg["entry_t"]))


def sync_cycle(db, symbol: str, sig_t: int, rows: list, st: dict) -> dict:
    """다시 계산한 결과(st)에 행을 맞춘다. 이미 닫힌 행은 고치지 않는다. 커밋은 호출자."""
    out = {"opened": 0, "closed": 0, "lines": []}
    have = {int(r.mode[3:]): r for r in rows}
    ref = _f(rows[0].hi7)
    for leg in st["legs"]:
        k = leg["stage"]
        r = have.get(k)
        if r is None:
            r = have[k] = _new_row(symbol, sig_t, ref, leg, st["stop"], st["tp"])
            db.add(r)
            out["opened"] += 1
            if k >= TG_STAGE:
                out["lines"].append(f"🔴 {symbol} SHORT {k}단계 {L.STAGES[k - 1]:,.0f} USDT 진입 {leg['entry']:.6g}")
        if r.status != "OPEN":
            continue
        if not leg["closed"]:
            r.sl_price, r.tp_price = Decimal(str(st["stop"])), Decimal(str(st["tp"]))
            continue
        pct = L.leg_pct(_f(r.entry_price), leg["exit"])
        r.status, r.exit_price, r.exit_reason, r.roi_pct, r.closed_at = "CLOSED", Decimal(str(leg["exit"])), leg["why"], Decimal(str(round(pct, 4))), W._dt(leg["exit_t"] + L.H1)
        out["closed"] += 1
    if st["over"]:
        top = have[max(have)]
        if st["over_why"] in (L.WAIT_TAIL, L.DEAD_WHY) and top.status == "CLOSED" and top.exit_reason in (L.SL_WHY, L.TIME_LOSS):
            top.exit_reason = (L.SL_WHY if top.exit_reason == L.SL_WHY else "기한") + L.WAIT_TAIL      # 끝 표시 — 다음부터 다시 계산하지 않는다
        tot = sum(L.STAGES[k - 1] * _f(r.roi_pct) / 100 for k, r in have.items() if r.roi_pct is not None)
        if len(have) >= TG_STAGE:
            out["lines"].append(f"{'✅' if tot > 0 else '❌'} {symbol} 사다리 끝({len(have)}단계까지 · {st['over_why'].strip('·')}) 합계 {tot:+,.1f} USDT")
    db.flush()
    return out


def universe(info: dict, tickers: list) -> list[str]:
    live = {s["symbol"] for s in (info or {}).get("symbols", [])
            if s.get("quoteAsset") == "USDT" and s.get("contractType") == "PERPETUAL" and s.get("status") == "TRADING" and is_coin(s)} - L.STABLES
    out = []
    for t in tickers or []:
        try:
            if t.get("symbol") in live and _f(t.get("quoteVolume") or 0) >= PRE_QV:
                out.append(t["symbol"])
        except (TypeError, ValueError):
            continue
    return sorted(out)


def _replay_one(db, bc, key: tuple[str, int], rows: list, now: int) -> dict:
    """순환 하나를 다시 계산해 행을 맞추고 커밋."""
    sym, sig_t = key
    entry_t, ref = int(rows[0].entry_ts), _f(rows[0].hi7)
    db.rollback()                                                           # 조회하는 동안 DB 연결을 붙들지 않는다
    st = L.replay(entry_t, ref, fetch_1h(bc, sym, entry_t - L.H4, now), upto=now // L.H1 * L.H1)
    fresh = _cycles(db, sym).get(key)
    out = sync_cycle(db, sym, sig_t, fresh, st) if fresh else {"opened": 0, "closed": 0, "lines": []}
    db.commit()
    return out


def run_newpeak_ladder_once() -> dict:
    stat: dict = {"mode": None, "active": 0, "replayed": 0, "left": 0, "scanned": 0, "failed": 0, "signals": 0, "opened": 0, "closed": 0, "full": 0, "errors": [], "skipped": None}
    r, now = get_redis_client(), W._now_ms()
    bar4 = now // L.H4 * L.H4 - L.H4                                        # 마지막으로 마감된 4시간봉
    lines: list[str] = []

    def done(why=None):
        stat["skipped"] = why
        _put(r, LAST_KEY, json.dumps({"at": now, **stat}))
        return stat
    with SessionLocal() as db:
        mode = W._setting(db, S_MODE, "shadow").lower()
        stat["mode"] = mode
        if mode in ("off", "0", "false"):
            return done("off")
        prog = _get_json(r, PROG_KEY)
        if prog.get("bar") != bar4:
            prog = {"bar": bar4, "tries": {}, "all": False}                 # tries: 순환 → 실패 횟수, −1 = 끝냄
        scanned = _get_json(r, SCAN_KEY).get("bar") == bar4
        if scanned and prog["all"]:
            stat["skipped"] = "done"
            return stat
        from app.integrations.binance.client import BinanceClient, get_ip_ban_remaining_sec
        if get_ip_ban_remaining_sec() > 0:
            return done("ip_ban")
        bc = BinanceClient(api_key="", api_secret="", is_testnet=False)     # 공개 시세만 — 키 없음
        why = None
        if not scanned:
            if now - (bar4 + L.H4) > SCAN_LATE:
                why = "scan_late"
            else:
                why = _scan(db, bc, now, bar4, stat, lines, get_ip_ban_remaining_sec)
            if why in (None, "scan_late"):
                _put(r, SCAN_KEY, json.dumps({"bar": bar4}))
        tries, budget = prog["tries"], PER_RUN
        cycles = _cycles(db)
        name = lambda k: f"{k[0]}:{k[1]}"                                   # noqa: E731
        todo = sorted((k for k in cycles if 0 <= tries.get(name(k), 0) < MAX_TRY and k[1] < bar4), key=lambda k: (tries.get(name(k), 0), k))
        for k in todo[:budget]:
            if get_ip_ban_remaining_sec() > 0:
                why = why or "ip_ban_mid"
                break
            try:
                out = _replay_one(db, bc, k, cycles[k], now)
                tries[name(k)] = -1
                stat["replayed"] += 1
                stat["opened"] += out["opened"]
                stat["closed"] += out["closed"]
                lines += out["lines"]
            except Exception as e:                                          # noqa: BLE001 — 한 순환 실패가 다른 순환을 막지 않게
                db.rollback()
                tries[name(k)] = tries.get(name(k), 0) + 1
                stat["errors"].append(f"{k[0]}:{type(e).__name__}")
                logger.warning("[Fix598] %s 다시 계산 실패: %s", k[0], type(e).__name__)
        now_open = _cycles(db)
        stat["active"] = len(now_open)
        stat["left"] = sum(1 for k in now_open if k[1] < bar4 and 0 <= tries.get(name(k), 0) < MAX_TRY)
        prog["all"] = stat["left"] == 0
        _put(r, PROG_KEY, json.dumps(prog))
        stat["errors"] = stat["errors"][:10]
        db.rollback()
        if lines and W._setting(db, S_TG, "1").lower() not in ("0", "false", "off"):
            try:
                from app.services.notification_service import NotificationService
                more = f"\n… 외 {len(lines) - 20}건" if len(lines) > 20 else ""
                NotificationService(db).send_system_alert(title="🧪 새 최고점 사다리 SHORT (그림자 · 주문 없음)", body="\n".join(lines[:20]) + more)
                db.commit()
            except Exception as e:                                          # noqa: BLE001
                db.rollback()
                logger.warning("[Fix598] 텔레그램 실패: %s", type(e).__name__)
    return done(why)


def _get_json(r, key: str) -> dict:
    """못 읽으면 빈 값 = 다시 한다(행은 중복되지 않는다)."""
    try:
        v = json.loads(r.get(key) or "{}")
        return v if isinstance(v, dict) else {}
    except Exception:                                                       # noqa: BLE001
        return {}


def _put(r, key: str, v: str) -> None:
    try:
        r.setex(key, 7 * 86_400, v)
    except Exception:                                                       # noqa: BLE001
        pass


def _scan(db, bc, now: int, bar4: int, stat: dict, lines: list, banned) -> str | None:
    """마감된 4시간봉 bar4 의 첫 신호. 돌려줌 = 다시 해야 하는 이유(None = 끝)."""
    from sqlalchemy import func, select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    try:
        names = universe(bc.get_exchange_info() or {}, bc.get_24hr_ticker() or [])
    except Exception as e:                                                  # noqa: BLE001
        return f"universe:{type(e).__name__}"
    if not names:
        return "universe_empty"
    found = []
    for sym in names:
        if banned() > 0:
            return "ip_ban_mid"
        try:
            bars = _bars(bc.get_klines(symbol=sym, interval="4h", limit=60) or [], L.H4, now, partial=True)
            stat["scanned"] += 1
            shut = [b for b in bars if "c" in b]
            px = next((L._num(b["o"]) for b in bars if b["t"] == bar4 + L.H4), None)
            if not shut or shut[-1]["t"] < bar4 or px is None:
                stat["failed"] += 1
                continue
            sig = L.first_signal(shut, bar4)
            if sig:
                found.append((sym, sig, px))
        except Exception as e:                                              # noqa: BLE001 — 한 종목 실패
            stat["failed"] += 1
            logger.warning("[Fix598] %s 4시간봉 실패: %s", sym, type(e).__name__)
    if stat["failed"] > max(1, FAIL_MAX * len(names)):
        return "too_many_missing"                                           # 아무것도 열지 않고 다음 회차에 다시
    stat["signals"] = len(found)
    retry, count = None, len(_cycles(db))
    for sym, sig, px in found:
        busy = list(_cycles(db, sym).items())
        if any(k[1] >= bar4 for k, _ in busy):
            continue                                                        # 이 봉에서 이미 열었다
        if busy:                                                            # 방금 끝났을 수 있다 — 먼저 맞춰 본다
            try:
                out = _replay_one(db, bc, *busy[0], now)
                stat["opened"] += out["opened"]
                stat["closed"] += out["closed"]
                lines += out["lines"]
            except Exception as e:                                          # noqa: BLE001
                db.rollback()
                retry = f"busy:{type(e).__name__}"
                continue
        last = db.execute(select(func.max(Row.entry_ts), func.max(Row.closed_at)).where(Row.mode.in_(L.MODES), Row.symbol == sym)).first()
        ended = W._dt(0) if last[1] is None else last[1] if last[1].tzinfo else last[1].replace(tzinfo=W._dt(0).tzinfo)
        if _cycles(db, sym) or ended > W._dt(bar4) or (last[0] or 0) > bar4:
            continue                                                        # 진행 중 · 이 봉 안에서 막 끝남(연구와 같게 다음 신호부터)
        if count >= L.MAX_CYCLES:
            stat["full"] += 1
            continue
        st = L.replay(sig["entry_t"], sig["ref"], [{"t": sig["entry_t"], "o": px}])
        db.add(_new_row(sym, bar4, sig["ref"], st["legs"][0], st["stop"], st["tp"]))
        db.commit()
        count += 1
        stat["opened"] += 1
    return retry
