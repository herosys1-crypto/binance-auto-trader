"""🧪 Fix 561 1시간봉 거래량 폭발 윗꼬리 SHORT(×30) 그림자 워커 — 주문 없음 (판정 = app/services/vsh.py).

매시 :12 (UTC) — 다른 15분 주기 잡(:1·:3·:4·:6·:7·:8·:9·:11 …)과 Fix 552/558/560 4시간봉 잡(:19·:23·:29)을 피한 자리.
  ① 열린 그림자 행(vsh·vsh15)을 1시간봉으로 재생해 닫는다(Fix 560 과 같은 순서 · 기한 10일).
  ② 코인마다 1시간봉 300개 → 막 마감한 봉이 신호면 진행 중 1시간봉 시가로 가상 SHORT 한 행(갈래마다).
     같은 갈래·같은 종목이 열려 있거나 그 시각보다 늦게 닫혔으면 새로 열지 않는다(연구 busy 와 같음).
  따라잡기 실행은 없다 — 한 번 놓친 시간의 신호는 버린다(그림자라 표본만 조금 준다, Claude가 정함).
  행은 pump_flip_trades 에 mode = 갈래 이름 · sl_price = 신호 봉 고가 ×1.05 · tp_price = 진입 ×0.90 / ×0.85.
🚫 실주문·인스턴스·계정 코드를 import 하지 않는다. 공개 시세만(키 없음).
설정: vsh_mode (기본 shadow · off = 끔 · on 이어도 그림자) · vsh_telegram 1|0 (기본 0 — 매일 보고로만, Claude가 정함)
🧪 Fix 568 (2026-12-18 사장님 「VSH 재도전 그림자 만들어줘」): 갈래 vshr = 같은 신호 + 손절 뒤 재도전 최대 3번 · 2.5R 익절
  (판정 = app/services/vsh_retry.py). 한 시도 = 한 행 · 같은 구간의 시도는 signal_ts 가 같다. 끄기 = vshr_mode = off (기본 shadow).
  off 는 새 시도만 막는다 — 이미 열린 vshr 행은 계속 청산해 영원히 OPEN 으로 남지 않게 한다(Claude가 정함). vsh_mode = off 면 전부 멈춤.
"""
from __future__ import annotations

import json
import logging
import time
from decimal import Decimal

from app.core.database import SessionLocal
from app.services import vsh as V
from app.services import vsh_retry as VR
from app.workers import btc_weak_short_worker as BW
from app.workers import pump_flip_worker as W
from app.workers.vsw_short_worker import _hours
from app.services import scan_bars as SB

logger = logging.getLogger(__name__)
PACE_S = 0.2             # 종목 사이 쉼(초) — Claude가 정함 · 1시간봉 301개 = 무게 2 · 약 520종목 ≈ 2~3분
WINDOW_1H = 300          # 판정에 쓰는 마감 1시간봉 수 — 볼밴 20·거래량 30·RSI 예열 (Claude가 정함)
LIMIT_1H = WINDOW_1H + 1 # + 진행 중 봉(진입 시가)
TITLE = "🧪 1시간봉 거래량 폭발 윗꼬리 SHORT ×30 (그림자 · 주문 없음)"
NAMES = {"vsh": "1H ×30 익절 −10%", "vsh15": "1H ×30 익절 −15%", VR.MODE: "1H ×30 재도전"}
RETRY_LOOKBACK_MS = 15 * 86_400_000   # 재도전 상태를 볼 구간 행 (신호 + 240시간보다 넉넉히, Claude가 정함)


def _manage(db, fetch, now: int, lines: list[str]) -> int:
    from sqlalchemy import select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    n = 0
    for row in db.execute(select(Row).where(Row.mode.in_(V.MODES + (VR.MODE,)), Row.status == "OPEN")).scalars().all():
        try:
            ts = int(row.entry_ts)
            if now < ts + V.H1:
                continue
            hrs = _hours(fetch, row.symbol, ts, now)
        except W.Banned:
            raise
        except Exception as e:                                       # noqa: BLE001 — 한 종목 실패가 다른 행을 막지 않는다
            logger.warning("[Fix561] %s 재생 조회 실패: %s", row.symbol, type(e).__name__)
            continue
        if not hrs or hrs[0]["t"] != ts or not BW._contig(hrs, V.H1):
            if hrs:
                logger.warning("[Fix561] %s 1시간봉 끊김 — 이번엔 건너뜀", row.symbol)
            continue
        try:
            if row.mode == VR.MODE:
                z = VR.replay(ts, float(row.entry_price), float(row.sl_price), float(row.tp_price), hrs)
            else:
                z = V.replay(row.mode, ts, float(row.entry_price), float(row.sl_price), hrs)
            if z is None:
                continue
            row.status, row.exit_reason = "CLOSED", z["why"]
            row.exit_price, row.roi_pct = Decimal(str(round(z["px"], 10))), Decimal(str(round(z["roi"], 4)))
            row.closed_at = W._dt(z["t"])
            db.commit()
        except Exception as e:                                       # noqa: BLE001 — 이 행만
            db.rollback()
            logger.warning("[Fix561] %s 재생·기록 실패: %s", row.symbol, type(e).__name__)
            continue
        n += 1
        if row.mode in V.LOUD:
            lines.append(f"🏁 {NAMES[row.mode]} {row.symbol} {z['why']} {z['roi'] * 10:+,.0f} USDT(증거금 1,000)")
    return n


def _ms(dt) -> int:
    """시간대 없는 datetime(sqlite 등)은 UTC 로 본다."""
    from datetime import timezone
    return int((dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp() * 1000)


def _retry_states(db, now: int) -> dict[str, dict]:
    """Fix 568: 종목마다 vshr 구간 상태(VR.plan) — 열림 / 재도전 대기 / 자유."""
    from collections import defaultdict
    from sqlalchemy import or_, select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    by: dict[str, list[dict]] = defaultdict(list)
    q = select(Row).where(Row.mode == VR.MODE, or_(Row.status == "OPEN", Row.signal_ts >= now - RETRY_LOOKBACK_MS))
    for r in db.execute(q).scalars().all():
        by[r.symbol].append({"signal_ts": int(r.signal_ts), "entry_ts": int(r.entry_ts), "status": r.status,
                             "roi": None if r.roi_pct is None else float(r.roi_pct),
                             "exit_t": None if r.closed_at is None else _ms(r.closed_at)})
    return {sym: VR.plan(rs, now) for sym, rs in by.items()}


def _scan(db, bc, fetch, now: int, stat: dict, lines: list[str], rmode: bool = False) -> None:
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    from app.services.pump_flip_live import non_coin_symbols
    from app.integrations.binance.client import get_ip_ban_remaining_sec
    tickers = bc.get_24hr_ticker()
    syms = sorted({str(t.get("symbol", "")) for t in (tickers if isinstance(tickers, list) else []) if str(t.get("symbol", "")).endswith("USDT")})
    drop = non_coin_symbols(db, syms)
    syms = [s for s in syms if s not in drop]
    stat["universe"] = len(syms)
    src = SB.Source.from_db(db, fetch, now, "vsh")       # Fix 563 — 공용 봉 저장소 먼저, 모자라면 REST
    src.pick(syms)
    rst = _retry_states(db, now) if rmode else {}
    stat["r_wait"] = sum(1 for x in rst.values() if x["kind"] == "retry")
    try:
        for sym in syms:
            if get_ip_ban_remaining_sec() > 0:
                stat["skipped"] = "ip_ban_mid"
                break
            try:
                done, live, used = src.window(sym, "1h", LIMIT_1H, fires=lambda d, s=rst.get(sym): bool(V.last_bar_signals(d[-WINDOW_1H:])) or (s is not None and VR.retry_due(d, s)))
            except W.Banned:
                raise
            except Exception as e:                                       # noqa: BLE001 — 거버너 거절(429) 등 = 이 종목만
                stat["failed"] += 1
                logger.debug("[Fix561] %s 1시간봉 실패: %s", sym, type(e).__name__)
                time.sleep(PACE_S)
                continue
            if used:                                                     # 저장소만 읽었으면 쉬지 않는다
                time.sleep(PACE_S)
            done = done[-WINDOW_1H:]
            if not done or not BW._contig(done, V.H1):
                continue
            entry_ts = done[-1]["t"] + V.H1
            if live is None or live["t"] != entry_ts or now - entry_ts >= V.H1:
                continue
            try:
                _one(db, Row, sym, done, live, entry_ts, stat, lines, rst.get(sym, {"kind": "free"}) if rmode else None)
            except Exception as e:                                       # noqa: BLE001 — 이 종목만
                db.rollback()
                stat["failed"] += 1
                logger.warning("[Fix561] %s 처리 실패: %s", sym, type(e).__name__)
    finally:
        stat["src"] = src.flush()


def _one(db, Row, sym: str, done: list[dict], live: dict, entry_ts: int, stat: dict, lines: list[str], rs: dict | None = None) -> None:
    sigs = V.last_bar_signals(done)
    if sigs:
        stat["sig"] += 1
    for mode, s in sigs.items():
        px = float(live["o"])
        if not 0 < px < s["stop"]:                                   # 연구: 진입가 ≥ 손절이면 건너뜀
            stat["above_stop"] += 1
            continue
        if BW._taken(db, mode, sym, entry_ts):
            continue
        db.add(Row(mode=mode, symbol=sym, side="SHORT", signal_ts=s["signal_ts"], entry_ts=entry_ts, entry_price=Decimal(str(px)),
                   sl_price=Decimal(str(round(s["stop"], 10))), tp_price=Decimal(str(round(V.tp_price(mode, px), 10))),
                   status="OPEN", opened_at=W._dt(entry_ts)))
        try:
            db.commit()
        except Exception as e:                                       # noqa: BLE001 — 같은 행이 이미 있음(동시 실행) 등
            db.rollback()
            logger.warning("[Fix561] %s %s 기록 실패: %s", mode, sym, type(e).__name__)
            continue
        stat["opened"] += 1
        if mode in V.LOUD:
            lines.append(f"🔴 {NAMES[mode]} SHORT {sym} {px:.6g} (손절 {s['stop']:.6g})")
    if rs is not None:                                               # vsh·vsh15 기록이 끝난 뒤 · 실패해도 그 둘에 영향 없음 (Gemini 심판)
        try:
            _retry_one(db, Row, sym, done, live, entry_ts, stat, sigs, rs)
        except Exception as e:                                       # noqa: BLE001 — vshr 만
            db.rollback()
            stat["r_fail"] = stat.get("r_fail", 0) + 1
            logger.warning("[Fix568] %s 재도전 처리 실패: %s", sym, type(e).__name__)


def _retry_one(db, Row, sym: str, done: list[dict], live: dict, entry_ts: int, stat: dict, sigs: dict, rs: dict) -> None:
    """Fix 568 vshr: 자유 + 신호 = 첫 시도 · 재도전 대기 + 재도전 봉 = 다음 시도. 열린 구간이면 아무것도 안 한다."""
    px = float(live["o"])
    if rs["kind"] == "free" and "vsh" in sigs:
        s = sigs["vsh"]
        lv, sig_ts, key = VR.first_levels(px, s["stop"]), s["signal_ts"], "r_first"
    elif rs["kind"] == "retry" and VR.retry_due(done, rs):
        raw = VR.retry_trigger(done)
        lv, sig_ts, key = (VR.retry_levels(px, raw) if raw is not None else None), rs["signal_ts"], "r_retry"
    else:
        return
    if lv is None:
        stat["r_skip"] = stat.get("r_skip", 0) + 1
        return
    if BW._taken(db, VR.MODE, sym, entry_ts):
        return
    sl, tp = lv
    db.add(Row(mode=VR.MODE, symbol=sym, side="SHORT", signal_ts=sig_ts, entry_ts=entry_ts, entry_price=Decimal(str(px)),
               sl_price=Decimal(str(round(sl, 10))), tp_price=Decimal(str(round(tp, 10))), status="OPEN", opened_at=W._dt(entry_ts)))
    try:
        db.commit()
    except Exception as e:                                       # noqa: BLE001 — 같은 행이 이미 있음(동시 실행) 등
        db.rollback()
        logger.warning("[Fix568] %s 기록 실패: %s", sym, type(e).__name__)
        return
    stat[key] = stat.get(key, 0) + 1


def run_vsh_short_once(now_ms: int | None = None) -> dict:
    stat: dict = {"mode": None, "universe": 0, "sig": 0, "opened": 0, "closed": 0, "failed": 0, "above_stop": 0, "skipped": None}
    lines: list[str] = []
    try:
        with SessionLocal() as db:
            stat["mode"] = W._setting(db, "vsh_mode", "shadow").lower()
            if stat["mode"] in ("off", "0", "false", "no"):
                stat["skipped"] = "off"
                return _save(stat)
            from app.integrations.binance.client import BinanceClient, get_ip_ban_remaining_sec
            if get_ip_ban_remaining_sec() > 0:
                stat["skipped"] = "ip_ban"
                return _save(stat)
            tg = W._setting(db, "vsh_telegram", "0").lower() in ("1", "true", "on", "yes")
            bc = BinanceClient(api_key="", api_secret="", is_testnet=False)     # 공개 시세만 — 키 없음
            now = now_ms or W._now_ms()

            def fetch(sym, interval, limit, start_ms):
                if get_ip_ban_remaining_sec() > 0:
                    raise W.Banned()
                kw = {"start_time": start_ms} if start_ms is not None else {}
                return bc.get_klines(symbol=sym, interval=interval, limit=limit, **kw) or []

            try:
                stat["closed"] = _manage(db, fetch, now, lines)
                rmode = W._setting(db, "vshr_mode", "shadow").lower() not in ("off", "0", "false", "no")
                _scan(db, bc, fetch, now, stat, lines, rmode)
            except W.Banned:
                db.rollback()
                stat["skipped"] = "ip_ban_mid"
            if tg and lines:
                try:
                    from app.services.notification_service import NotificationService
                    NotificationService(db).send_system_alert(title=TITLE, body="\n".join(lines))
                except Exception as e:                                      # noqa: BLE001
                    logger.warning("[Fix561] 텔레그램 실패: %s", type(e).__name__)
    except Exception as e:                                                  # noqa: BLE001 — 잡이 죽지 않게
        logger.exception("[Fix561] 실패: %s", type(e).__name__)
        stat["skipped"] = f"error:{type(e).__name__}"
    return _save(stat)


def _save(stat: dict) -> dict:
    try:
        from app.core.redis_client import get_redis_client
        get_redis_client().setex("vsh:last", 3 * 86_400, json.dumps({"at": W._now_ms(), **stat}, ensure_ascii=False))
    except Exception:                                                       # noqa: BLE001
        pass
    logger.info("[Fix561] 1시간봉 거래량 폭발 윗꼬리 SHORT 그림자 %s", stat)
    return stat
