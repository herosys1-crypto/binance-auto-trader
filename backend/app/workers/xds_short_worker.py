"""🧪 Fix 558 극단적 이탈 후 추세 반전 SHORT 그림자 워커 — 주문 없음 (판정 = app/services/xds/shadow.py).

4시간봉 마감 뒤 :23 · :53(따라잡기) — UTC 0·4·8·12·16·20시 (Fix 552 의 :19·:49 와 겹치지 않게).
  ① 열린 그림자 행(xdsA·xdsA0·xdsB·xdsC)을 1시간봉으로 재생해 닫는다(사다리 익절·추적·시간 손절 = Fix 557 백테스트와 같은 함수).
  ② 코인마다 4시간봉 300개 → 막 마감한 봉에서 갈래 신호가 나면 그 다음 4시간봉 시가로 가상 SHORT 한 행.
     같은 갈래·같은 종목이 열려 있거나 그 시각보다 늦게 닫혔으면 새로 열지 않는다(겹침 없음 — 백테스트 busy 와 같음).
  행은 pump_flip_trades 에 mode = 갈래 이름으로 — 다른 잡은 모두 자기 mode 로만 읽는다.
  이 갈래의 행에서 hi7 칸 = 신호 봉 ATR14 (추적 손절 폭 재생용), tp_price = 1R 익절가(참고).
🚫 실주문·인스턴스·계정 코드를 import 하지 않는다. 공개 시세만(키 없음).
설정: xds_mode (기본 shadow · off = 끔 · on 이어도 그림자) · xds_telegram 1|0
"""
from __future__ import annotations

import json
import logging
import time
from decimal import Decimal

from app.core.database import SessionLocal
from app.services.xds import shadow as XS
from app.workers import btc_weak_short_worker as BW
from app.workers import pump_flip_worker as W
from app.services import scan_bars as SB

logger = logging.getLogger(__name__)
PACE_S = 0.25            # 종목 사이 쉼(초) — Claude가 정함 · 4시간봉 300개 = 무게 2 → 분당 약 480
WINDOW_4H = 300          # 판정에 쓰는 마감 4시간봉 수 — 지표 예열 60 + 이벤트·스윙 여유 (Claude가 정함)
LIMIT_4H = WINDOW_4H + 1 # + 진행 중 봉(진입 시가) · 무게는 그대로 2
HOLD_DAYS = 11           # 시간 손절 60×4H = 10일 + 여유 — 재생 조회 최대 길이
TITLE = "🧪 극단적 이탈 SHORT (그림자 · 주문 없음)"
NAMES = {"xdsA": "A 공격형(상단 재진입)", "xdsA0": "A 공격형", "xdsB": "B 확인형", "xdsC": "C 추세 확인형"}


def _hours(fetch, sym: str, ts: int, now: int) -> list[dict]:
    out: list[dict] = []
    start, end = ts, min(now, ts + HOLD_DAYS * 24 * XS.H1)
    while start < end:
        page, _ = BW._bars(fetch(sym, "1h", 1000, start), XS.H1, now)
        page = [b for b in page if start <= b["t"] < end]
        if not page:
            break
        out += page
        if len(page) < 1000:
            break
        start = page[-1]["t"] + XS.H1
    return out


def _manage(db, fetch, now: int, lines: list[str]) -> int:
    from sqlalchemy import select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    n = 0
    for row in db.execute(select(Row).where(Row.mode.in_(XS.MODES), Row.status == "OPEN")).scalars().all():
        ts = int(row.entry_ts)
        if now < ts + XS.H1 or row.hi7 is None:
            continue
        try:
            hrs = _hours(fetch, row.symbol, ts, now)
        except W.Banned:
            raise
        except Exception as e:                                       # noqa: BLE001 — 한 종목 실패가 다른 행을 막지 않는다
            logger.warning("[Fix558] %s 재생 조회 실패: %s", row.symbol, type(e).__name__)
            continue
        if hrs and (hrs[0]["t"] != ts or not BW._contig(hrs, XS.H1)):
            logger.warning("[Fix558] %s 1시간봉 끊김 — 이번엔 건너뜀", row.symbol)
            continue
        try:
            z = XS.replay(row.mode, ts, float(row.sl_price), float(row.hi7), hrs)
            if z is None:
                continue
            row.status, row.exit_reason = "CLOSED", z["why"][:10]
            row.exit_price, row.roi_pct = Decimal(str(round(z["px"], 10))), Decimal(str(round(z["roi"], 4)))
            row.closed_at = W._dt(z["t"])
            db.commit()
        except Exception as e:                                       # noqa: BLE001 — 재생·기록 오류는 이 행만(다른 행·새 진입·알림은 계속)
            db.rollback()
            logger.warning("[Fix558] %s 재생·기록 실패: %s", row.symbol, type(e).__name__)
            continue
        n += 1
        if row.mode in XS.LOUD:
            lines.append(f"🏁 {NAMES[row.mode]} {row.symbol} {z['why']} {z['R']:+.2f}R (증거금 대비 {z['roi']:+.1f}%)")
    return n


def _scan(db, bc, fetch, now: int, stat: dict, lines: list[str]) -> None:
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    from app.services.pump_flip_live import non_coin_symbols
    from app.integrations.binance.client import get_ip_ban_remaining_sec
    btc, _ = BW._bars(fetch("BTCUSDT", "4h", LIMIT_4H, None), XS.H4, now)
    btc_close = {b["t"]: b["c"] for b in btc}
    tickers = bc.get_24hr_ticker()
    syms = sorted({str(t.get("symbol", "")) for t in (tickers if isinstance(tickers, list) else []) if str(t.get("symbol", "")).endswith("USDT")})
    drop = non_coin_symbols(db, syms)
    syms = [s for s in syms if s not in drop]
    stat["universe"] = len(syms)
    src = SB.Source.from_db(db, fetch, now, "xds")       # Fix 563 — 공용 봉 저장소 먼저, 모자라면 REST
    src.pick(syms)
    try:
        for sym in syms:
            if get_ip_ban_remaining_sec() > 0:
                stat["skipped"] = "ip_ban_mid"
                break
            try:
                done, live, used = src.window(sym, "4h", LIMIT_4H, fires=lambda d: bool(XS.last_bar_signals(d[-WINDOW_4H:], btc_close)))
            except W.Banned:
                raise
            except Exception as e:                                       # noqa: BLE001 — 거버너 거절(429) 등 = 이 종목만 건너뜀(:53 에 다시 본다)
                stat["failed"] += 1
                logger.debug("[Fix558] %s 4시간봉 실패: %s", sym, type(e).__name__)
                time.sleep(PACE_S)
                continue
            if used:                                                     # 저장소만 읽었으면 쉬지 않는다
                time.sleep(PACE_S)
            if not done or not BW._contig(done, XS.H4):
                continue
            entry_ts = done[-1]["t"] + XS.H4
            if live is None or live["t"] != entry_ts or now - entry_ts >= XS.H4:
                continue
            try:
                _one(db, Row, sym, done[-WINDOW_4H:], live, entry_ts, btc_close, stat, lines)
            except Exception as e:                                       # noqa: BLE001 — 판정·기록 오류는 이 종목만(다른 종목·알림은 계속)
                db.rollback()
                stat["failed"] += 1
                logger.warning("[Fix558] %s 처리 실패: %s", sym, type(e).__name__)
    finally:
        stat["src"] = src.flush()


def _one(db, Row, sym: str, done: list[dict], live: dict, entry_ts: int, btc_close: dict, stat: dict, lines: list[str]) -> None:
    """한 종목: 맨 끝 마감 봉 갈래 신호 → 겹침·수량 확인 → 그림자 행."""
    sigs = XS.last_bar_signals(done, btc_close)
    for mode, s in sigs.items():
        stat["sig"][mode] += 1
        if BW._taken(db, mode, sym, entry_ts):
            continue
        px = float(live["o"])
        chk = XS.entry_check(mode, px, s["stop"])
        if not chk.get("ok"):
            stat["no_size"] += 1
            continue
        entry = px * (1 - XS.arm_cfg(mode)["risk"]["slippage"])
        db.add(Row(mode=mode, symbol=sym, side="SHORT", signal_ts=s["signal_ts"], entry_ts=entry_ts, entry_price=Decimal(str(px)),
                   sl_price=Decimal(str(round(s["stop"], 10))), tp_price=Decimal(str(round(entry - chk["R"], 10))),
                   hi7=Decimal(str(round(s["atr"], 10))), status="OPEN", opened_at=W._dt(entry_ts)))
        try:
            db.commit()
        except Exception as e:                                   # noqa: BLE001 — 같은 행이 이미 있음(동시 실행) 등
            db.rollback()
            logger.warning("[Fix558] %s %s 기록 실패: %s", mode, sym, type(e).__name__)
            continue
        stat["opened"] += 1
        if mode in XS.LOUD:
            lines.append(f"🔴 {NAMES[mode]} SHORT {sym} {px:.6g} (손절 {s['stop']:.6g} · 과열 최고 {s['peak_overheat']:.0f} · 소진 {s['exhaustion']:.0f})")


def run_xds_short_once(now_ms: int | None = None) -> dict:
    stat: dict = {"mode": None, "universe": 0, "sig": {m: 0 for m in XS.MODES}, "opened": 0, "closed": 0, "failed": 0, "no_size": 0, "skipped": None}
    lines: list[str] = []
    try:
        with SessionLocal() as db:
            stat["mode"] = W._setting(db, "xds_mode", "shadow").lower()
            if stat["mode"] in ("off", "0", "false", "no"):
                stat["skipped"] = "off"
                return _save(stat)
            from app.integrations.binance.client import BinanceClient, get_ip_ban_remaining_sec
            if get_ip_ban_remaining_sec() > 0:
                stat["skipped"] = "ip_ban"
                return _save(stat)
            tg = W._setting(db, "xds_telegram", "1").lower() not in ("0", "false", "off", "no")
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
                    logger.warning("[Fix558] 텔레그램 실패: %s", type(e).__name__)
    except Exception as e:                                                  # noqa: BLE001 — 잡이 죽지 않게
        logger.exception("[Fix558] 실패: %s", type(e).__name__)
        stat["skipped"] = f"error:{type(e).__name__}"
    return _save(stat)


def _save(stat: dict) -> dict:
    try:
        from app.core.redis_client import get_redis_client
        get_redis_client().setex("xds:last", 3 * 86_400, json.dumps({"at": W._now_ms(), **stat}, ensure_ascii=False))
    except Exception:                                                       # noqa: BLE001
        pass
    logger.info("[Fix558] 극단적 이탈 SHORT 그림자 %s", stat)
    return stat
