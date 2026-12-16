"""🧪 Fix 560 거래량 폭발 윗꼬리 SHORT(2Z 표시 자리) 그림자 워커 — 주문 없음 (판정 = app/services/vsw.py).

4시간봉 마감 뒤 :29 · :59(따라잡기) — UTC 0·4·8·12·16·20시 (Fix 552 :19·:49 · Fix 558 :23·:53 와 겹치지 않게).
  ① 열린 그림자 행(vsw·vswc)을 1시간봉으로 재생해 닫는다(손절·익절·기한 10일 = 연구 sim 과 같은 순서).
  ② 코인마다 4시간봉 300개 → 막 마감한 봉 기준 갈래 신호면 진행 중 4시간봉 시가로 가상 SHORT 한 행.
     같은 갈래·같은 종목이 열려 있거나 그 시각보다 늦게 닫혔으면 새로 열지 않는다(연구 busy 와 같음).
  행은 pump_flip_trades 에 mode = 갈래 이름 · sl_price = 신호 봉 고가 ×1.05 · tp_price = 진입 ×0.85.
🚫 실주문·인스턴스·계정 코드를 import 하지 않는다. 공개 시세만(키 없음).
설정: vsw_mode (기본 shadow · off = 끔 · on 이어도 그림자) · vsw_telegram 1|0 (기본 0 — 하루 약 10건이라 매일 보고로만, Claude가 정함)
"""
from __future__ import annotations

import json
import logging
import time
from decimal import Decimal

from app.core.database import SessionLocal
from app.services import vsw as V
from app.workers import btc_weak_short_worker as BW
from app.workers import pump_flip_worker as W
from app.services import scan_bars as SB

logger = logging.getLogger(__name__)
PACE_S = 0.25            # 종목 사이 쉼(초) — Claude가 정함 · 4시간봉 300개 = 무게 2
WINDOW_4H = 300          # 판정에 쓰는 마감 4시간봉 수 — 볼밴 20·거래량 30·RSI 예열 (Claude가 정함)
LIMIT_4H = WINDOW_4H + 1 # + 진행 중 봉(진입 시가)
HOLD_DAYS = V.DAYS + 1   # 재생 조회 최대 길이
TITLE = "🧪 거래량 폭발 윗꼬리 SHORT (그림자 · 주문 없음)"
NAMES = {"vsw": "다음 봉 시가", "vswc": "확인 진입"}


def _hours(fetch, sym: str, ts: int, now: int) -> list[dict]:
    out: list[dict] = []
    start, end = ts, min(now, ts + HOLD_DAYS * 24 * V.H1)
    while start < end:
        page, _ = BW._bars(fetch(sym, "1h", 1000, start), V.H1, now)
        page = [b for b in page if start <= b["t"] < end]
        if not page:
            break
        out += page
        if len(page) < 1000:
            break
        start = page[-1]["t"] + V.H1
    return out


def _manage(db, fetch, now: int, lines: list[str]) -> int:
    from sqlalchemy import select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    n = 0
    for row in db.execute(select(Row).where(Row.mode.in_(V.MODES), Row.status == "OPEN")).scalars().all():
        try:
            ts = int(row.entry_ts)
            if now < ts + V.H1:
                continue
            hrs = _hours(fetch, row.symbol, ts, now)
        except W.Banned:
            raise
        except Exception as e:                                       # noqa: BLE001 — 한 종목 실패가 다른 행을 막지 않는다
            logger.warning("[Fix560] %s 재생 조회 실패: %s", row.symbol, type(e).__name__)
            continue
        if not hrs or hrs[0]["t"] != ts or not BW._contig(hrs, V.H1):
            if hrs:
                logger.warning("[Fix560] %s 1시간봉 끊김 — 이번엔 건너뜀", row.symbol)
            continue
        try:
            z = V.replay(row.mode, ts, float(row.entry_price), float(row.sl_price), hrs)
            if z is None:
                continue
            row.status, row.exit_reason = "CLOSED", z["why"]
            row.exit_price, row.roi_pct = Decimal(str(round(z["px"], 10))), Decimal(str(round(z["roi"], 4)))
            row.closed_at = W._dt(z["t"])
            db.commit()
        except Exception as e:                                       # noqa: BLE001 — 이 행만(다른 행·새 진입·알림은 계속)
            db.rollback()
            logger.warning("[Fix560] %s 재생·기록 실패: %s", row.symbol, type(e).__name__)
            continue
        n += 1
        if row.mode in V.LOUD:
            lines.append(f"🏁 {NAMES[row.mode]} {row.symbol} {z['why']} {z['roi'] * 10:+,.0f} USDT(증거금 1,000)")
    return n


def _scan(db, bc, fetch, now: int, stat: dict, lines: list[str]) -> None:
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    from app.services.pump_flip_live import non_coin_symbols
    from app.integrations.binance.client import get_ip_ban_remaining_sec
    tickers = bc.get_24hr_ticker()
    syms = sorted({str(t.get("symbol", "")) for t in (tickers if isinstance(tickers, list) else []) if str(t.get("symbol", "")).endswith("USDT")})
    drop = non_coin_symbols(db, syms)
    syms = [s for s in syms if s not in drop]
    stat["universe"] = len(syms)
    src = SB.Source.from_db(db, fetch, now, "vsw")       # Fix 563 — 공용 봉 저장소 먼저, 모자라면 REST
    src.pick(syms)
    try:
        for sym in syms:
            if get_ip_ban_remaining_sec() > 0:
                stat["skipped"] = "ip_ban_mid"
                break
            try:
                done, live, used = src.window(sym, "4h", LIMIT_4H, fires=lambda d: bool(V.last_bar_signals(d[-WINDOW_4H:])))
            except W.Banned:
                raise
            except Exception as e:                                       # noqa: BLE001 — 거버너 거절(429) 등 = 이 종목만(:59 에 다시 본다)
                stat["failed"] += 1
                logger.debug("[Fix560] %s 4시간봉 실패: %s", sym, type(e).__name__)
                time.sleep(PACE_S)
                continue
            if used:                                                     # 저장소만 읽었으면 쉬지 않는다
                time.sleep(PACE_S)
            done = done[-WINDOW_4H:]
            if not done or not BW._contig(done, V.H4):
                continue
            entry_ts = done[-1]["t"] + V.H4
            if live is None or live["t"] != entry_ts or now - entry_ts >= V.H4:
                continue
            try:
                _one(db, Row, sym, done, live, entry_ts, stat, lines)
            except Exception as e:                                       # noqa: BLE001 — 이 종목만
                db.rollback()
                stat["failed"] += 1
                logger.warning("[Fix560] %s 처리 실패: %s", sym, type(e).__name__)
    finally:
        stat["src"] = src.flush()


def _one(db, Row, sym: str, done: list[dict], live: dict, entry_ts: int, stat: dict, lines: list[str]) -> None:
    for mode, s in V.last_bar_signals(done).items():
        stat["sig"][mode] += 1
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
            logger.warning("[Fix560] %s %s 기록 실패: %s", mode, sym, type(e).__name__)
            continue
        stat["opened"] += 1
        if mode in V.LOUD:
            lines.append(f"🔴 {NAMES[mode]} SHORT {sym} {px:.6g} (손절 {s['stop']:.6g})")


def run_vsw_short_once(now_ms: int | None = None) -> dict:
    stat: dict = {"mode": None, "universe": 0, "sig": {m: 0 for m in V.MODES}, "opened": 0, "closed": 0, "failed": 0, "above_stop": 0, "skipped": None}
    lines: list[str] = []
    try:
        with SessionLocal() as db:
            stat["mode"] = W._setting(db, "vsw_mode", "shadow").lower()
            if stat["mode"] in ("off", "0", "false", "no"):
                stat["skipped"] = "off"
                return _save(stat)
            from app.integrations.binance.client import BinanceClient, get_ip_ban_remaining_sec
            if get_ip_ban_remaining_sec() > 0:
                stat["skipped"] = "ip_ban"
                return _save(stat)
            tg = W._setting(db, "vsw_telegram", "0").lower() in ("1", "true", "on", "yes")
            bc = BinanceClient(api_key="", api_secret="", is_testnet=False)     # 공개 시세만 — 키 없음
            now = now_ms or W._now_ms()

            def fetch(sym, interval, limit, start_ms):
                if get_ip_ban_remaining_sec() > 0:
                    raise W.Banned()
                kw = {"start_time": start_ms} if start_ms is not None else {}
                return bc.get_klines(symbol=sym, interval=interval, limit=limit, **kw) or []

            try:
                stat["closed"] = _manage(db, fetch, now, lines)
                _scan(db, bc, fetch, now, stat, lines)
            except W.Banned:
                db.rollback()
                stat["skipped"] = "ip_ban_mid"
            if tg and lines:
                try:
                    from app.services.notification_service import NotificationService
                    NotificationService(db).send_system_alert(title=TITLE, body="\n".join(lines))
                except Exception as e:                                      # noqa: BLE001
                    logger.warning("[Fix560] 텔레그램 실패: %s", type(e).__name__)
    except Exception as e:                                                  # noqa: BLE001 — 잡이 죽지 않게
        logger.exception("[Fix560] 실패: %s", type(e).__name__)
        stat["skipped"] = f"error:{type(e).__name__}"
    return _save(stat)


def _save(stat: dict) -> dict:
    try:
        from app.core.redis_client import get_redis_client
        get_redis_client().setex("vsw:last", 3 * 86_400, json.dumps({"at": W._now_ms(), **stat}, ensure_ascii=False))
    except Exception:                                                       # noqa: BLE001
        pass
    logger.info("[Fix560] 거래량 폭발 윗꼬리 SHORT 그림자 %s", stat)
    return stat
