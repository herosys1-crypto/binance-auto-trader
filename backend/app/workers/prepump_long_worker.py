"""🧪 Fix 515 장기 하락 뒤 급등 초입 LONG — 일봉 그림자 가족 (2026-12-07 사장님 「그림자 가족으로 개발 진행해줘」).

판정은 app/services/prepump_long.py (순수 함수). 🚫 주문 없음 — pump_flip_trades(mode "prepump", side LONG) 가상 행 + 텔레그램 한 줄.
실주문·인스턴스 코드를 import 하지 않는다. 설정이 "on" 이어도 그림자.

15분마다(:09 :24 :39 :54 — 급등 정점 잡 :01/:04/:06/:08/:11… 과 겹치지 않게).
  · 대상 = USDT 무기한 TRADING 중 코인만(underlyingType COIN · TRADFI 제외) — 거래소 정보 하루 캐시.
  · 종목당 하루 한 번(Redis prepump:state:{sym} 의 lastb = 처리한 마지막 일봉 open). 열린 가상 포지션 종목 먼저,
    그다음 오래 못 본 종목부터 회차당 최대 IDLE_CAP 개. 일봉 마감 직후 UTC 00:00~01:00 은 쉰다(서버 IP 무게가 튀는 시간).
  · 일봉 200개 공개 klines(키 없음). IP 차단이면 조회 전에 멈춘다.
설정: prepump_mode(기본 shadow · off = 끔) · prepump_params JSON(Params 키, 범위 밖은 기본) · prepump_telegram(기본 1).
"""
from __future__ import annotations

import json
import logging
from decimal import Decimal

from app.core.database import SessionLocal
from app.core.redis_client import get_redis_client
from app.services import prepump_long as P
from app.services.pump_flip import roi_pct
from app.workers import pump_flip_worker as W

logger = logging.getLogger(__name__)
MODE = "prepump"
PREFIX = "prepump"
BARS = 200
IDLE_CAP = 150            # 회차당 종목 수 (Claude가 정함 — 15분 × 4회면 하루 600종목)
QUIET_UTC = (0, 1)
STATE_TTL = 3 * 86_400
UNIVERSE_TTL = 86_400


def _k(kind: str, sym: str = "") -> str:
    return f"{PREFIX}:{kind}:{sym}" if sym else f"{PREFIX}:{kind}"


def params_of(raw: str | None) -> P.Params:
    try:
        d = json.loads(raw) if raw else None
    except ValueError:
        d = None
    return P.Params.from_dict(d if isinstance(d, dict) else None)


def coin_universe(r, bc) -> list[str]:
    raw = r.get(_k("universe"))
    if raw:
        try:
            return list(json.loads(raw))
        except ValueError:
            pass
    info = bc.get_exchange_info() or {}
    syms = sorted(s["symbol"] for s in info.get("symbols", [])
                  if s.get("quoteAsset") == "USDT" and s.get("contractType") == "PERPETUAL"
                  and s.get("status") == "TRADING" and P.is_coin(s))
    if syms:
        r.setex(_k("universe"), UNIVERSE_TTL, json.dumps(syms))
    return syms


def _latest_closed_day(now_ms: int) -> int:
    return now_ms // P.D1 * P.D1 - P.D1


def process_symbol(db, sym: str, bars: list[dict], p: P.Params, now_ms: int, last_entry_t: int | None) -> list[str]:
    """이 종목의 열린 가상 포지션 청산 → 새 신호 진입. 텔레그램 줄을 돌려준다(커밋은 호출자)."""
    from sqlalchemy import select
    from sqlalchemy.exc import IntegrityError
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    lines: list[str] = []
    for row in db.execute(select(Row).where(Row.mode == MODE, Row.symbol == sym, Row.status == "OPEN")).scalars().all():
        if not bars or bars[0]["t"] > int(row.entry_ts):                  # 받은 창이 진입보다 늦게 시작 = 판정 못 함(놓친 봉) → 건너뜀
            logger.warning("[prepump] %s 진입 %s 가 일봉 창 밖 — 청산 판정 보류", sym, row.entry_ts)
            continue
        after = [b for b in bars if b["t"] >= int(row.entry_ts)]          # 진입(마감) 뒤에 열린 일봉부터
        r = P.walk_exit(float(row.entry_price), float(row.sl_price), float(row.tp_price), after, p.hold_days,
                        entry_t=int(row.entry_ts))
        if r is None:
            continue
        px, why, t = r
        roi = roi_pct("LONG", float(row.entry_price), px, 2)
        row.status, row.exit_price, row.exit_reason = "CLOSED", Decimal(str(px)), why
        row.roi_pct, row.closed_at = Decimal(str(roi)), W._dt(t + P.D1)
        lines.append(f"🧪[그림자·바닥 LONG] {sym} {why} {px:.6g} · 증거금 대비 {roi:+.1f}%")
    i = len(bars) - 1
    if i < 0 or bars[i]["t"] != _latest_closed_day(now_ms):
        return lines
    sig = P.signal_at(bars, i, p)
    if sig is None:
        return lines
    if last_entry_t is not None and sig["entry_t"] - last_entry_t < p.cooldown_days * P.D1:
        return lines
    wr = P.weekly_rsi(bars)
    grade_a = wr is not None and wr <= 40
    row = Row(mode=MODE, symbol=sym, side="LONG", signal_ts=sig["t"], entry_ts=sig["entry_t"],
              entry_price=Decimal(str(sig["price"])), sl_price=Decimal(str(sig["sl"])), tp_price=Decimal(str(sig["tp"])),
              hi7=Decimal(str(sig["hi120"])), prior_pump=grade_a, status="OPEN", opened_at=W._dt(sig["entry_t"]))
    try:
        with db.begin_nested():
            db.add(row)
    except IntegrityError:
        return lines
    lines.append(f"🧪[그림자·바닥 LONG] 🟢 {sym} 진입 {sig['price']:.6g} · 120일 고점 대비 −{sig['dd'] * 100:.0f}% ({sig['base']}) · "
                 f"거래대금 {sig['mult']:.1f}배 · 손절 {sig['sl']:.6g} · 익절 {sig['tp']:.6g}"
                 + (f" · A등급(주봉 RSI {wr:.0f})" if grade_a else ""))
    return lines


def run_prepump_long_once() -> dict:
    from sqlalchemy import func, select
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    stat: dict = {"mode": None, "universe": 0, "done": 0, "opened": 0, "closed": 0, "skipped": None}
    r = get_redis_client()
    now = W._now_ms()
    with SessionLocal() as db:
        mode = W._setting(db, "prepump_mode", "shadow").lower()
        stat["mode"] = mode
        if mode in ("off", "0", "false"):
            stat["skipped"] = "off"
            return stat
        from app.integrations.binance.client import BinanceClient, get_ip_ban_remaining_sec
        if get_ip_ban_remaining_sec() > 0:
            stat["skipped"] = "ip_ban"
            r.setex(_k("last"), 3 * 86_400, json.dumps({"at": now, **stat}))
            return stat
        p = params_of(W._setting(db, "prepump_params", ""))
        tg = W._setting(db, "prepump_telegram", "1").lower() not in ("0", "false", "off")
        bc = BinanceClient(api_key="", api_secret="", is_testnet=False)     # 공개 시세만 — 키 없음
        try:
            universe = coin_universe(r, bc)
        except Exception as e:                           # noqa: BLE001 — 새 종목만 건너뛰고 열린 포지션은 계속
            stat["skipped"] = f"universe:{type(e).__name__}"
            universe = []
        stat["universe"] = len(universe)
        open_syms = sorted(set(db.execute(select(Row.symbol).where(Row.mode == MODE, Row.status == "OPEN")).scalars().all()))
        latest = _latest_closed_day(now)
        quiet = QUIET_UTC[0] <= (now % P.D1) // 3_600_000 < QUIET_UTC[1]

        def lastb(sym):
            try:
                return int((json.loads(r.get(_k("state", sym)) or "{}")).get("lastb", 0) or 0)
            except (ValueError, TypeError):
                return 0
        if quiet:
            stat["skipped"] = "quiet"
            todo = []
        else:
            seen = {s: lastb(s) for s in set(universe) | set(open_syms)}
            due = [s for s, b in seen.items() if b < latest]
            busy = [s for s in open_syms if s in due]
            idle = sorted((s for s in due if s not in open_syms and s in universe), key=lambda s: (seen[s], s))
            todo = (busy + idle)[:max(IDLE_CAP, len(busy))]
        lines: list[str] = []
        for sym in todo:
            if get_ip_ban_remaining_sec() > 0:
                stat["skipped"] = "ip_ban_mid"
                break
            try:
                bars = P.bars_from_klines(bc.get_klines(symbol=sym, interval="1d", limit=BARS) or [], now)
                if not bars or bars[-1]["t"] != latest:          # 최신 마감 봉이 안 왔으면 다음 회차
                    continue
                last_e = db.execute(select(func.max(Row.entry_ts)).where(Row.mode == MODE, Row.symbol == sym)).scalar()
                out = process_symbol(db, sym, bars, p, now, int(last_e) if last_e is not None else None)
                db.commit()
            except Exception as e:                       # noqa: BLE001 — 한 종목 실패는 다음 종목을 막지 않는다
                db.rollback()
                logger.warning("[prepump] %s 건너뜀: %s", sym, type(e).__name__)
                continue
            for ln in out:
                stat["opened" if "진입" in ln else "closed"] += 1
            lines.extend(out)
            r.setex(_k("state", sym), STATE_TTL, json.dumps({"lastb": latest}))
            stat["done"] += 1
        if tg and lines:
            try:
                from app.services.notification_service import NotificationService
                NotificationService(db).send_system_alert(title="🧪 장기 하락 뒤 급등 초입 LONG (그림자 · 주문 없음)",
                                                          body="\n".join(lines))
                db.commit()
            except Exception as e:                       # noqa: BLE001
                logger.warning("[prepump] 텔레그램 실패: %s", type(e).__name__)
    r.setex(_k("last"), 3 * 86_400, json.dumps({"at": now, **stat}))
    return stat
