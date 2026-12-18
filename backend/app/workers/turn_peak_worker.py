"""🧪 Fix 569 급등 꺾임 SHORT 그림자 워커 — 4갈래 tpk0·tpk7·tpkA·tpkB · 주문 없음 (판정 = app/services/turn_peak.py).

매시 :44 UTC (다른 잡 분과 겹치지 않는 자리).
  ① 열린 그림자 행(tpk*)을 1시간봉으로 재생해 닫는다(계단 잠금 · 기한 10일).
  ② 지정가 대기 행(tpk7w·tpkBw · status WAIT)을 1시간봉으로 확인 → 체결이면 거래 행(tpk7·tpkB) OPEN + 대기 행 FILLED,
     끝나면 status CLOSED + exit_reason(체결·기한·불가·손절폭·겹침) — status 칸이 6자라 이유는 exit_reason 에.
  ③ 4시간봉이 막 마감한 시간(UTC 0·4·8·12·16·20시 :44)에만 코인마다 4시간봉 300개로 신호를 본다.
     T → tpk0(진행 중 4시간봉 시가 진입) + tpk7w·tpkBw 대기 행 · A → tpkA(진행 중 4시간봉 시가 진입).
     같은 갈래·같은 종목이 열려 있거나(대기 포함) 그 시각보다 늦게 닫혔으면 새로 열지 않는다. 따라잡기 없음(그림자 · Claude가 정함).
행은 pump_flip_trades: 거래 행 sl_price = 첫 손절 · tp_price = 진입 × (1 − 2d)(첫 잠금 자리 · 표시용).
  대기 행 entry_ts = 신호 봉 끝 · entry_price = 신호 종가 · sl_price = 손절 기준 · tp_price = 지정가(tpk7w) / 급락 기준가(tpkBw).
🚫 실주문·인스턴스·계정 코드를 import 하지 않는다. 공개 시세만(키 없음).
설정: turnpk_mode (기본 shadow · off = 새 신호·새 체결 멈춤, 열린 행 청산은 계속 · on 이어도 그림자) · turnpk_telegram 1|0 (기본 0)
"""
from __future__ import annotations

import json
import logging
import time
from decimal import Decimal

from app.core.database import SessionLocal
from app.services import scan_bars as SB
from app.services import turn_peak as T
from app.workers import btc_weak_short_worker as BW
from app.workers import pump_flip_worker as W

logger = logging.getLogger(__name__)
PACE_S = 0.25            # 종목 사이 쉼(초) — Claude가 정함
WINDOW_4H = 300          # 판정에 쓰는 마감 4시간봉 수 (Claude가 정함)
LIMIT_4H = WINDOW_4H + 1
TITLE = "🧪 급등 꺾임 SHORT 4갈래 (그림자 · 주문 없음)"
NAMES = {"tpk0": "꺾임 즉시", "tpk7": "꺾임 +7% 반등", "tpkA": "정점 다이버전스", "tpkB": "첫 급락 뒤 +10% 반등"}
WAIT_MS = (T.WIN4 * 2 + 2) * T.H4     # 대기 행이 볼 수 있는 최대 길이(급락 찾기 10일 + 지정가 10일)


def _off(v: str) -> bool:
    return v.lower() in ("off", "0", "false", "no")


def _hours(fetch, sym: str, start: int, now: int, span: int) -> list[dict]:
    """start 부터 now 까지(최대 span) 마감 1시간봉을 1,000개씩."""
    out: list[dict] = []
    end = min(now, start + span)
    while start < end:
        page, _ = BW._bars(fetch(sym, "1h", 1000, start), T.H1, now)
        page = [b for b in page if start <= b["t"] < end]
        if not page:
            break
        out += page
        if len(page) < 1000:
            break
        start = page[-1]["t"] + T.H1
    return out


def _manage(db, fetch, now: int, lines: list[str]) -> int:
    from sqlalchemy import select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    n = 0
    for row in db.execute(select(Row).where(Row.mode.in_(T.MODES), Row.status == "OPEN")).scalars().all():
        try:
            ts = int(row.entry_ts)
            if now < ts + T.H1:
                continue
            hrs = _hours(fetch, row.symbol, ts, now, (T.DAYS + 1) * 86_400_000)
        except W.Banned:
            raise
        except Exception as e:                                       # noqa: BLE001 — 한 종목 실패가 다른 행을 막지 않는다
            logger.warning("[Fix569] %s 재생 조회 실패: %s", row.symbol, type(e).__name__)
            continue
        if not hrs or hrs[0]["t"] != ts or not BW._contig(hrs, T.H1):
            continue
        try:
            e, sl = float(row.entry_price), float(row.sl_price)
            z = T.replay(ts, e, sl, (sl - e) / e, hrs, row.mode in T.LIMIT_MODES)
            if z is None:
                continue
            row.status, row.exit_reason = "CLOSED", z["why"]
            row.exit_price, row.roi_pct = Decimal(str(round(z["px"], 10))), Decimal(str(round(z["roi"], 4)))
            row.closed_at = W._dt(z["t"])
            db.commit()
        except Exception as e:                                       # noqa: BLE001 — 이 행만
            db.rollback()
            logger.warning("[Fix569] %s 재생·기록 실패: %s", row.symbol, type(e).__name__)
            continue
        n += 1
        lines.append(f"🏁 {NAMES.get(row.mode, row.mode)} {row.symbol} {z['why']} {z['roi'] * 10:+,.0f} USDT(증거금 1,000)")
    return n


def _resolve(db, fetch, now: int, stat: dict, lines: list[str], allow_fill: bool) -> None:
    """대기 행 → 체결·만료·불가. allow_fill=False(꺼짐)면 체결은 하지 않고 만료·정리만."""
    from sqlalchemy import select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    back = {w: m for m, w in T.WAIT.items()}
    for row in db.execute(select(Row).where(Row.mode.in_(tuple(back)), Row.status == "WAIT")).scalars().all():
        kind = back[row.mode]
        sig = {"signal_ts": int(row.signal_ts), "close": float(row.entry_price), "stop": float(row.sl_price)}
        t0 = int(row.entry_ts)
        try:
            hrs = _hours(fetch, row.symbol, t0, now, WAIT_MS) if now > t0 else []
        except W.Banned:
            raise
        except Exception as e:                                       # noqa: BLE001
            logger.warning("[Fix569] %s 대기 조회 실패: %s", row.symbol, type(e).__name__)
            continue
        if hrs and (hrs[0]["t"] != t0 or not BW._contig(hrs, T.H1)):
            hrs = []                                   # 끊긴 시세 = 판단 안 함 → 아래 wait · 강제 정리에는 도달 (Gemini 심판 — 영원히 WAIT 방지)
        z = T.limit_fill(kind, sig, hrs, now) if hrs else {"state": "wait"}
        try:
            if z["state"] == "fill" and allow_fill:
                lv = T.levels(z["px"], sig["stop"])
                if lv is None:
                    row.status, row.exit_reason, row.closed_at = "CLOSED", "손절폭", W._dt(z["t"])
                    stat["w_skip"] = stat.get("w_skip", 0) + 1
                elif BW._taken(db, kind, row.symbol, z["t"]):
                    row.status, row.exit_reason, row.closed_at = "CLOSED", "겹침", W._dt(z["t"])
                    stat["w_skip"] = stat.get("w_skip", 0) + 1
                else:
                    sl, d = lv
                    db.add(Row(mode=kind, symbol=row.symbol, side="SHORT", signal_ts=int(row.signal_ts), entry_ts=z["t"],
                               entry_price=Decimal(str(round(z["px"], 10))), sl_price=Decimal(str(round(sl, 10))),
                               tp_price=Decimal(str(round(z["px"] * (1 - 2 * d), 10))), status="OPEN", opened_at=W._dt(z["t"])))
                    row.status, row.exit_reason, row.closed_at = "CLOSED", "체결", W._dt(z["t"])
                    stat["filled"] = stat.get("filled", 0) + 1
                    lines.append(f"🔴 {NAMES[kind]} SHORT {row.symbol} {z['px']:.6g} (손절 {sl:.6g})")
            elif z["state"] == "fill":                               # 꺼짐 동안 체결 조건 성립 = 그 기회는 버린다(켜질 때 소급 체결 없음 · Gemini 3차)
                row.status, row.exit_reason, row.closed_at = "CLOSED", "꺼짐", W._dt(z["t"])
                stat["w_end"] = stat.get("w_end", 0) + 1
            elif z["state"] in ("expired", "none"):
                row.status = "CLOSED"                                # status 는 6자 — 끝난 이유는 exit_reason
                row.exit_reason, row.closed_at = ("기한" if z["state"] == "expired" else "불가"), W._dt(now)
                stat["w_end"] = stat.get("w_end", 0) + 1
            elif now >= t0 + WAIT_MS + 86_400_000:                   # 시세가 끝까지 안 와도(상장 폐지 등) 영원히 WAIT 로 남지 않게
                row.status, row.exit_reason, row.closed_at = "CLOSED", "시세없음", W._dt(now)
                stat["w_end"] = stat.get("w_end", 0) + 1
            else:
                continue
            db.commit()
        except Exception as e:                                       # noqa: BLE001 — 이 행만 (같은 행 이미 있음 등)
            db.rollback()
            logger.warning("[Fix569] %s 대기 처리 실패: %s", row.symbol, type(e).__name__)


def _busy(db, mode: str, sym: str, ts: int) -> bool:
    """거래 행 열림·늦게 닫힘·같은 시각 + (지정가 갈래면) 대기 행 WAIT."""
    from sqlalchemy import select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    if BW._taken(db, mode, sym, ts):
        return True
    w = T.WAIT.get(mode)
    if w is None:
        return False
    q = select(Row.id).where(Row.mode == w, Row.symbol == sym, (Row.status == "WAIT") | (Row.entry_ts == ts))
    return db.execute(q).first() is not None


def _scan(db, bc, fetch, now: int, stat: dict, lines: list[str]) -> None:
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    from app.services.pump_flip_live import non_coin_symbols
    from app.integrations.binance.client import get_ip_ban_remaining_sec
    tickers = bc.get_24hr_ticker()
    syms = sorted({str(t.get("symbol", "")) for t in (tickers if isinstance(tickers, list) else []) if str(t.get("symbol", "")).endswith("USDT")})
    drop = non_coin_symbols(db, syms)
    syms = [s for s in syms if s not in drop]
    stat["universe"] = len(syms)
    src = SB.Source.from_db(db, fetch, now, "turnpk")
    src.pick(syms)
    try:
        for sym in syms:
            if get_ip_ban_remaining_sec() > 0:
                stat["skipped"] = "ip_ban_mid"
                break
            try:
                done, live, used = src.window(sym, "4h", LIMIT_4H, fires=lambda d: bool(T.signals(d[-WINDOW_4H:])))
            except W.Banned:
                raise
            except Exception as e:                                   # noqa: BLE001 — 이 종목만
                stat["failed"] += 1
                logger.debug("[Fix569] %s 4시간봉 실패: %s", sym, type(e).__name__)
                time.sleep(PACE_S)
                continue
            if used:
                time.sleep(PACE_S)
            done = done[-WINDOW_4H:]
            if not done or not BW._contig(done, T.H4):
                continue
            entry_ts = done[-1]["t"] + T.H4
            if live is None or live["t"] != entry_ts or now - entry_ts >= T.H1 + 30 * 60_000:
                continue
            try:
                _one(db, Row, sym, done, live, entry_ts, stat, lines)
            except Exception as e:                                   # noqa: BLE001 — 이 종목만
                db.rollback()
                stat["failed"] += 1
                logger.warning("[Fix569] %s 처리 실패: %s", sym, type(e).__name__)
    finally:
        stat["src"] = src.flush()


def _one(db, Row, sym: str, done: list[dict], live: dict, entry_ts: int, stat: dict, lines: list[str]) -> None:
    sigs = T.signals(done)
    if not sigs:
        return
    stat["sig"] += 1
    px = float(live["o"])
    adds = []
    for k, mode in (("T", "tpk0"), ("A", "tpkA")):
        s = sigs.get(k)
        if s is None:
            continue
        lv = T.levels(px, s["stop"])
        if lv is None:
            stat["above_stop"] += 1
            continue
        if _busy(db, mode, sym, entry_ts):
            continue
        sl, d = lv
        adds.append((mode, Row(mode=mode, symbol=sym, side="SHORT", signal_ts=s["signal_ts"], entry_ts=entry_ts, entry_price=Decimal(str(px)),
                               sl_price=Decimal(str(round(sl, 10))), tp_price=Decimal(str(round(px * (1 - 2 * d), 10))),
                               status="OPEN", opened_at=W._dt(entry_ts))))
    s = sigs.get("T")
    if s is not None:
        for kind, w in T.WAIT.items():
            if _busy(db, kind, sym, entry_ts):
                continue
            ref = s["close"] * (1 + T.BUMP7) if kind == "tpk7" else s["close"] * (1 - T.DROP_B)
            adds.append((w, Row(mode=w, symbol=sym, side="SHORT", signal_ts=s["signal_ts"], entry_ts=entry_ts,
                                entry_price=Decimal(str(s["close"])), sl_price=Decimal(str(round(s["stop"], 10))),
                                tp_price=Decimal(str(round(ref, 10))), status="WAIT", opened_at=W._dt(entry_ts))))
    for mode, row in adds:                                           # 갈래마다 따로 저장 — 한 갈래 실패가 다른 갈래를 막지 않는다
        db.add(row)
        try:
            db.commit()
        except Exception as e:                                       # noqa: BLE001 — 같은 행 이미 있음(동시 실행) 등
            db.rollback()
            logger.warning("[Fix569] %s %s 기록 실패: %s", mode, sym, type(e).__name__)
            continue
        stat["opened" if mode in T.MODES else "waiting"] += 1
        if mode in T.MODES:
            lines.append(f"🔴 {NAMES[mode]} SHORT {sym} {px:.6g} (손절 {float(row.sl_price):.6g})")


def run_turn_peak_once(now_ms: int | None = None) -> dict:
    stat: dict = {"mode": None, "universe": 0, "sig": 0, "opened": 0, "waiting": 0, "closed": 0, "failed": 0, "above_stop": 0,
                  "scan": False, "skipped": None}
    lines: list[str] = []
    try:
        with SessionLocal() as db:
            stat["mode"] = W._setting(db, "turnpk_mode", "shadow").lower()
            on = not _off(stat["mode"])
            from app.integrations.binance.client import BinanceClient, get_ip_ban_remaining_sec
            if get_ip_ban_remaining_sec() > 0:
                stat["skipped"] = "ip_ban"
                return _save(stat)
            tg = W._setting(db, "turnpk_telegram", "0").lower() in ("1", "true", "on", "yes")
            bc = BinanceClient(api_key="", api_secret="", is_testnet=False)     # 공개 시세만 — 키 없음
            now = now_ms or W._now_ms()

            def fetch(sym, interval, limit, start_ms):
                if get_ip_ban_remaining_sec() > 0:
                    raise W.Banned()
                kw = {"start_time": start_ms} if start_ms is not None else {}
                return bc.get_klines(symbol=sym, interval=interval, limit=limit, **kw) or []

            try:
                stat["closed"] = _manage(db, fetch, now, lines)           # 꺼져도 열린 행은 끝까지 닫는다
                _resolve(db, fetch, now, stat, lines, on)
                stat["closed"] += _manage(db, fetch, now, lines)          # 방금 체결된 행이 이미 지난 시간에 끝났으면 바로 닫는다
                if not on:
                    stat["skipped"] = "off"
                elif now % T.H4 < T.H1:                                   # 4시간봉이 막 마감한 시간에만 신호
                    stat["scan"] = True
                    _scan(db, bc, fetch, now, stat, lines)
            except W.Banned:
                db.rollback()
                stat["skipped"] = "ip_ban_mid"
            if tg and lines:
                try:
                    from app.services.notification_service import NotificationService
                    NotificationService(db).send_system_alert(title=TITLE, body="\n".join(lines))
                except Exception as e:                                    # noqa: BLE001
                    logger.warning("[Fix569] 텔레그램 실패: %s", type(e).__name__)
    except Exception as e:                                                # noqa: BLE001 — 잡이 죽지 않게
        logger.exception("[Fix569] 실패: %s", type(e).__name__)
        stat["skipped"] = f"error:{type(e).__name__}"
    return _save(stat)


def _save(stat: dict) -> dict:
    try:
        from app.core.redis_client import get_redis_client
        get_redis_client().setex("turnpk:last", 3 * 86_400, json.dumps({"at": W._now_ms(), **stat}, ensure_ascii=False))
    except Exception:                                                     # noqa: BLE001
        pass
    logger.info("[Fix569] 급등 꺾임 SHORT 그림자 %s", stat)
    return stat
