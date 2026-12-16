"""🧪 Fix 552 비트코인 OBV·MACD 약세 SHORT 그림자 워커 — 주문 없음 (판정 = app/services/btc_weak_short.py).

4시간봉 마감 뒤 :19 · :49(따라잡기) — UTC 0·4·8·12·16·20시.
  ① 열린 그림자 행(bwk1·bwk0)을 1시간봉으로 재생해 닫는다.
  ② 비트코인 어제 일봉이 약세(OBV<20일 평균 & MACD 히스토<0)일 때만 코인 4시간봉을 훑는다 — 아니면 봉 조회 0.
     막 마감한 4시간봉에서 조건이 막 켜진 종목 → 그 봉 마감 시각의 1시간봉 시가로 가상 SHORT 한 행.
     같은 갈래·같은 종목이 열려 있거나 그 시각보다 늦게 닫혔으면 새로 열지 않는다(겹침 없음).
  행은 pump_flip_trades 에 mode = bwk1(후보)·bwk0(비교)로 — 다른 잡은 모두 자기 mode 로만 읽는다.
🚫 실주문·인스턴스·계정 코드를 import 하지 않는다. 공개 시세만(키 없음).
Fix 554: 국면이 약세로 바뀐 첫 실행에 텔레그램 한 줄(📉) — Redis btcweak:regime 에 지난 국면.
설정: btcweak_mode (기본 shadow · off = 끔 · on 이어도 그림자) · btcweak_params(JSON, btc_weak_short.Params) · btcweak_telegram 1|0
"""
from __future__ import annotations

import json
import logging
import time
from decimal import Decimal

from app.core.database import SessionLocal
from app.services import btc_weak_short as B
from app.workers import pump_flip_worker as W
from app.services import scan_bars as SB

logger = logging.getLogger(__name__)
LOUD = "bwk1"            # 알림은 후보 갈래만
PACE_S = 0.25            # 종목 사이 쉼(초) — Claude가 정함 · 4시간봉 300개 = 무게 2 → 분당 약 480
LIMIT_4H = 300           # 180봉 창 + 지표 예열
TITLE = "🧪 비트코인 약세 SHORT (그림자 · 주문 없음)"
REGIME_KEY = "btcweak:regime"   # Fix 554 지난 실행의 국면 — 약세로 바뀐 첫 실행에 한 번 알림(TTL 없음)
FLIP_LINE = "📉 비트코인 국면이 약세로 바뀌었습니다 (어제 일봉 OBV<20일 평균 · MACD 히스토<0) → 오늘부터 새 진입 가능"


def _prev_regime() -> int | None:
    """지난 실행의 국면(-1·0·1). 없거나 깨졌거나 Redis 실패면 None(= 처음 → 약세면 알림)."""
    try:
        from app.core.redis_client import get_redis_client
        v = get_redis_client().get(REGIME_KEY)
        g = json.loads(v).get("g") if v else None
        return g if type(g) is int and g in (-1, 0, 1) else None
    except Exception:                                                       # noqa: BLE001
        return None


def _keep_regime(g: int, now: int) -> None:
    try:
        from app.core.redis_client import get_redis_client
        get_redis_client().set(REGIME_KEY, json.dumps({"g": g, "at": now}))
    except Exception:                                                       # noqa: BLE001
        pass


def _bars(raw, step: int, now: int, vol: bool = True) -> tuple[list[dict], dict | None]:
    """거래소 행 → (마감 봉 오름차순, 진행 중 봉 또는 None). 깨진 행에서 멈춘다."""
    done, live = [], None
    for x in raw or []:
        try:
            b = {"t": int(x[0]), "o": float(x[1]), "h": float(x[2]), "l": float(x[3]), "c": float(x[4]), "v": float(x[5])}
        except (TypeError, ValueError, IndexError):
            break
        if not all(0 < b[k] < float("inf") for k in "ohlc") or not 0 <= b["v"] < float("inf"):
            break
        if b["t"] + step <= now:
            done.append(b)
        elif b["t"] <= now:
            live = b
    return done, live


def _contig(bars: list[dict], step: int) -> bool:
    return all(bars[k]["t"] - bars[k - 1]["t"] == step for k in range(1, len(bars)))


def _hours(fetch, sym: str, ts: int, now: int) -> list[dict]:
    """진입 시각부터 지금까지(최대 30일) 1시간봉을 1,000개씩 나눠 끝까지 받는다."""
    out: list[dict] = []
    start, end = ts, min(now, ts + B.DAYS * 24 * B.H)
    while start < end:
        page, _ = _bars(fetch(sym, "1h", 1000, start), B.H, now)
        page = [b for b in page if start <= b["t"] < end]
        if not page:
            break
        out += page
        if len(page) < 1000:
            break
        start = page[-1]["t"] + B.H
    return out


def _manage(db, fetch, now: int, lines: list[str]) -> int:
    """열린 행 재생. 닫을 때마다 커밋하고 알림 줄을 lines 에 바로 넣는다(뒤에서 차단돼도 알림이 남게)."""
    from sqlalchemy import select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    n = 0
    for row in db.execute(select(Row).where(Row.mode.in_(tuple(B.MODES)), Row.status == "OPEN")).scalars().all():
        ts = int(row.entry_ts)
        if now < ts + B.H:
            continue
        try:
            hrs = _hours(fetch, row.symbol, ts, now)
        except W.Banned:
            raise
        except Exception as e:                                       # noqa: BLE001 — 한 종목 실패가 다른 행을 막지 않는다
            logger.warning("[Fix552] %s 재생 조회 실패: %s", row.symbol, type(e).__name__)
            continue
        if hrs and (hrs[0]["t"] != ts or not _contig(hrs, B.H)):
            logger.warning("[Fix552] %s 1시간봉 끊김 — 이번엔 건너뜀", row.symbol)
            continue
        z = B.replay(float(row.entry_price), float(row.sl_price), float(row.tp_price), hrs, now)
        if z is None:
            continue
        row.status, row.exit_reason = "CLOSED", z["why"]
        row.exit_price, row.roi_pct = Decimal(str(round(z["px"], 10))), Decimal(str(round(z["roi"], 4)))
        row.closed_at = W._dt(z["t"])
        db.commit()
        n += 1
        if row.mode == LOUD:
            lines.append(f"🏁 SHORT {row.symbol} {z['why']} {z['roi']:+.1f}% (증거금 1,000 이면 {z['roi'] * 10:+,.0f} USDT)")
    return n


def _taken(db, mode: str, sym: str, entry_ts: int) -> bool:
    from sqlalchemy import or_, select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    q = select(Row.id).where(Row.mode == mode, Row.symbol == sym, Row.side == "SHORT",
                             or_(Row.status == "OPEN", Row.closed_at > W._dt(entry_ts), Row.entry_ts == entry_ts))
    return db.execute(q).first() is not None


def _scan(db, bc, fetch, now: int, p: B.Params, stat: dict, lines: list[str]) -> None:
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    from app.services.pump_flip_live import non_coin_symbols
    from app.integrations.binance.client import get_ip_ban_remaining_sec
    tickers = bc.get_24hr_ticker()
    syms = sorted({str(t.get("symbol", "")) for t in (tickers if isinstance(tickers, list) else []) if str(t.get("symbol", "")).endswith("USDT")})
    drop = non_coin_symbols(db, syms)
    syms = [s for s in syms if s not in drop]
    stat["universe"] = len(syms)
    src = SB.Source.from_db(db, fetch, now, "btcweak")       # Fix 563 — 공용 봉 저장소 먼저, 모자라면 REST
    src.pick(syms)
    try:
        for sym in syms:
            if get_ip_ban_remaining_sec() > 0:
                stat["skipped"] = "ip_ban_mid"
                break
            try:
                done, live, used = src.window(sym, "4h", LIMIT_4H, fires=lambda d: any(B.coin_fire(d, p).values()))
            except W.Banned:
                raise
            except Exception as e:                                       # noqa: BLE001 — 거버너 거절(429) 등 = 이 종목만 건너뜀(:49 에 다시 본다)
                stat["failed"] += 1
                logger.debug("[Fix552] %s 4시간봉 실패: %s", sym, type(e).__name__)
                time.sleep(PACE_S)
                continue
            if used:                                                     # 저장소만 읽었으면 쉬지 않는다
                time.sleep(PACE_S)
            if not done or not _contig(done, B.H4):
                continue
            sig = done[-1]
            entry_ts = sig["t"] + B.H4
            if live is None or live["t"] != entry_ts or now - entry_ts >= B.H4:
                continue
            fire = B.coin_fire(done, p)
            for mode, on in fire.items():
                if not on:
                    continue
                stat["sig"][mode] += 1
                if _taken(db, mode, sym, entry_ts):
                    continue
                px = live["o"]
                db.add(Row(mode=mode, symbol=sym, side="SHORT", signal_ts=sig["t"], entry_ts=entry_ts, entry_price=Decimal(str(px)),
                           sl_price=Decimal(str(round(px * (1 + p.sl), 10))), tp_price=Decimal(str(round(px * (1 - p.tp), 10))),
                           status="OPEN", opened_at=W._dt(entry_ts)))
                try:
                    db.commit()
                except Exception as e:                                   # noqa: BLE001 — 같은 행이 이미 있음(동시 실행) 등
                    db.rollback()
                    logger.warning("[Fix552] %s %s 기록 실패: %s", mode, sym, type(e).__name__)
                    continue
                stat["opened"] += 1
                if mode == LOUD:
                    lines.append(f"🔴 SHORT {sym} {px:.6g} (손절 {px * (1 + p.sl):.6g} · 익절 {px * (1 - p.tp):.6g} · 최장 {B.DAYS}일)")
    finally:
        stat["src"] = src.flush()


def run_btc_weak_short_once(now_ms: int | None = None) -> dict:
    stat: dict = {"mode": None, "regime": None, "universe": 0, "sig": {m: 0 for m in B.MODES}, "opened": 0, "closed": 0, "failed": 0, "skipped": None, "flip": False}
    lines: list[str] = []
    try:
        with SessionLocal() as db:
            stat["mode"] = W._setting(db, "btcweak_mode", "shadow").lower()
            if stat["mode"] in ("off", "0", "false", "no"):
                stat["skipped"] = "off"
                return _save(stat)
            from app.integrations.binance.client import BinanceClient, get_ip_ban_remaining_sec
            if get_ip_ban_remaining_sec() > 0:
                stat["skipped"] = "ip_ban"
                return _save(stat)
            p = B.Params.from_raw(W._setting(db, "btcweak_params", ""))
            tg = W._setting(db, "btcweak_telegram", "1").lower() not in ("0", "false", "off", "no")
            bc = BinanceClient(api_key="", api_secret="", is_testnet=False)     # 공개 시세만 — 키 없음
            now = now_ms or W._now_ms()

            def fetch(sym, interval, limit, start_ms):
                if get_ip_ban_remaining_sec() > 0:
                    raise W.Banned()
                kw = {"start_time": start_ms} if start_ms is not None else {}
                return bc.get_klines(symbol=sym, interval=interval, limit=limit, **kw) or []

            flip = False
            try:
                stat["closed"] = _manage(db, fetch, now, lines)
                daily, _ = _bars(fetch("BTCUSDT", "1d", 400, None), B.DAY, now)
                stat["regime"] = B.btc_regime(daily) if daily and _contig(daily, B.DAY) and daily[-1]["t"] + B.DAY == now - now % B.DAY else None   # 어제 일봉까지 있어야
                if stat["regime"] == B.WEAK and _prev_regime() != B.WEAK:
                    flip = True
                    lines.insert(0, FLIP_LINE)
                if stat["regime"] == B.WEAK:
                    _scan(db, bc, fetch, now, p, stat, lines)
            except W.Banned:
                db.rollback()
                stat["skipped"] = "ip_ban_mid"
            sent = False
            if tg and lines:
                try:
                    from app.services.notification_service import NotificationService
                    NotificationService(db).send_system_alert(title=TITLE, body="\n".join(lines))
                    sent = True
                except Exception as e:                                      # noqa: BLE001
                    logger.warning("[Fix552] 텔레그램 실패: %s", type(e).__name__)
            stat["flip"] = flip
            if stat["regime"] is not None and (not flip or sent or not tg):   # 바뀜 알림이 실패하면 다음 실행(:49)에 다시
                _keep_regime(stat["regime"], now)
    except Exception as e:                                                  # noqa: BLE001 — 잡이 죽지 않게
        logger.exception("[Fix552] 실패: %s", type(e).__name__)
        stat["skipped"] = f"error:{type(e).__name__}"
    return _save(stat)


def _save(stat: dict) -> dict:
    try:
        from app.core.redis_client import get_redis_client
        get_redis_client().setex("btcweak:last", 3 * 86_400, json.dumps({"at": W._now_ms(), **stat}, ensure_ascii=False))
    except Exception:                                                       # noqa: BLE001
        pass
    logger.info("[Fix552] 비트코인 약세 SHORT 그림자 %s", stat)
    return stat
