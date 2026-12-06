"""🧪 Fix 514 급등 정점 SHORT 한 번 추가(2~3배) — 그림자 기록 (2026-12-07 사장님 「둘 다 그림자로 만들어줘고 로직을 만들어 준비해줘」).

근거: scripts/entry_condition_study/pump_add_study_2026_12_07.py (4시간봉 522종목 180일 재생)
  SHORT 가 1시간봉 종가 기준 진입가보다 10% 불리할 때 한 번 추가(손절가·익절가는 1차 그대로):
  지금 SHORT 54건 +756 → 2배 +1,168 · 3배 +1,373 / 완화 SHORT +886 → +1,818 · +2,284 — 두 반기 모두 +, 방아쇠 5·8·10% 모두 +.
  LONG 추가는 손해 → SHORT 만. 손실 뒤 2~3배 재진입은 규칙마다 부호가 바뀌어 만들지 않았다.
  최악 건·최대 낙폭도 2~3배로 커진다(지금 SHORT 최악 −50 → −124) — 그래서 실주문 전에 그림자로 본다.

🚫 주문 없음 — pump_flip_trades 에 가상 행(mode add4h = 4H 1차 · add4x = 완화 가족 1차)과 텔레그램 한 줄만.
   실주문·인스턴스 코드를 import 하지 않는다. 1차 기록·판정(pump_flip_worker / pump_flip_tf_worker)은 건드리지 않고 읽기만.
추가 행 = 1차와 같은 symbol·side·signal_ts·손절가·익절가 · 진입 = 방아쇠 1시간봉 종가 · 청산 = 1차 청산과 같은 가격·사유·시각.
roi_pct 는 증거금 대비 % 라 2배·3배는 보고할 때 증거금 200·300 을 곱한다(행 하나로 둘 다).

설정: pumpflip_add_mode (기본 shadow · off = 끔 · on 이어도 그림자) · pumpflip_add_params {"trigger": 0.10} (0.02~0.24, 값은 Claude가 정함 —
   연구의 주 방아쇠 10%. 1차 SHORT 손절이 최대 25% 라 그 안쪽).
15분마다 :11 :26 :41 :56 (4H :01·재시도 :04·:08 · 봉 감시 :06·:21… 과 겹치지 않게).
"""
from __future__ import annotations

import json
import logging
from datetime import timedelta
from decimal import Decimal

from app.core.database import SessionLocal
from app.services import pump_flip as PF
from app.workers import pump_flip_worker as W

logger = logging.getLogger(__name__)
H1 = 3_600_000
BASE_TO_ADD = {"shadow": "add4h", "shadow4x": "add4x"}
TRIGGER_DEFAULT = 0.10
TRIGGER_BOUNDS = (0.02, 0.24)
LOOK_OPEN_DAYS = 12      # 1차 보유 기한 10일 + 여유
LOOK_CLOSED_DAYS = 2     # 막 닫힌 1차도 한 번 더 본다(워커가 쉬던 사이 추가·청산 따라잡기)
MAX_1H = 1500            # klines 한 번 최대 (10일 = 240봉)


def trigger_of(raw: str | None) -> float:
    try:
        d = json.loads(raw) if raw else {}
        t = float(d.get("trigger", TRIGGER_DEFAULT)) if isinstance(d, dict) else TRIGGER_DEFAULT
    except (TypeError, ValueError):
        return TRIGGER_DEFAULT
    return t if t == t and TRIGGER_BOUNDS[0] <= t <= TRIGGER_BOUNDS[1] else TRIGGER_DEFAULT


def find_add(entry: float, sl: float, closes: list[tuple[int, float]], entry_ts: int, until_ms: int,
             trigger: float) -> tuple[int, float] | None:
    """SHORT 1차 뒤 처음으로 1시간봉 종가가 진입가 × (1+trigger) 이상이고 아직 손절가 아래인 봉 (마감 시각, 종가)."""
    level = entry * (1 + trigger) * (1 - 1e-12)   # 110/100 = 1.1000000000000001 이라 정확히 +10% 가 빠지지 않게 (Fix 512 와 같은 교훈)
    for t, c in closes:
        if t <= entry_ts or t > until_ms:
            continue
        if c >= level and c < sl:
            return t, c
    return None


def _closes_1h(fetch, sym: str, start_ms: int, until_ms: int, now_ms: int) -> list[tuple[int, float]]:
    """[start, until] 안에 **마감된** 1시간봉 (마감 시각, 종가)."""
    start = start_ms // H1 * H1
    limit = int(min(MAX_1H, max(2, (min(until_ms, now_ms) - start) // H1 + 2)))
    rows = fetch(sym, "1h", limit, start) or []
    out = []
    for x in rows:
        try:
            t_open, c = int(x[0]), float(x[4])
        except (TypeError, ValueError, IndexError):
            continue
        t_close = t_open + H1
        if t_close <= now_ms and t_close <= until_ms:
            out.append((t_close, c))
    out.sort()
    return out


def _aware(dt):
    from datetime import timezone
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)   # DB 는 timestamptz — 시험용 sqlite 대비


def _ms(dt) -> int | None:
    return int(_aware(dt).timestamp() * 1000) if dt else None


def run_pump_flip_add_once() -> dict:
    from sqlalchemy import select
    from app.models.pump_flip_trade import PumpFlipTrade
    stat: dict = {"mode": None, "bases": 0, "added": 0, "closed": 0, "skipped": None}
    with SessionLocal() as db:
        mode = W._setting(db, "pumpflip_add_mode", "shadow").lower()
        stat["mode"] = mode
        if mode in ("off", "0", "false"):
            stat["skipped"] = "off"
            return stat
        from app.integrations.binance.client import BinanceClient, get_ip_ban_remaining_sec
        if get_ip_ban_remaining_sec() > 0:
            stat["skipped"] = "ip_ban"
            return stat
        trig = trigger_of(W._setting(db, "pumpflip_add_params", ""))
        tg = W._setting(db, "pumpflip_tf_telegram", "1").lower() not in ("0", "false", "off")
        bc = BinanceClient(api_key="", api_secret="", is_testnet=False)     # 공개 시세만 — 키 없음
        now = W._now_ms()
        now_dt = W._dt(now)

        def fetch(sym, interval, limit, start_ms):
            if get_ip_ban_remaining_sec() > 0:
                raise W.Banned()
            return bc.get_klines(symbol=sym, interval=interval, limit=limit, start_time=start_ms) or []

        bases = db.execute(select(PumpFlipTrade).where(
            PumpFlipTrade.mode.in_(tuple(BASE_TO_ADD)), PumpFlipTrade.side == "SHORT",
            PumpFlipTrade.opened_at >= now_dt - timedelta(days=LOOK_OPEN_DAYS),
        )).scalars().all()
        bases = [b for b in bases if b.status == "OPEN" or (b.closed_at and _aware(b.closed_at) >= now_dt - timedelta(days=LOOK_CLOSED_DAYS))]
        # 조회 창 밖으로 나간 1차라도 추가 행이 OPEN 이면 닫으러 간다 (/duel 감사 — 영구 OPEN 방지)
        seen = {(b.mode, b.symbol, b.signal_ts) for b in bases}
        add_to_base = {v: k for k, v in BASE_TO_ADD.items()}
        for a in db.execute(select(PumpFlipTrade).where(PumpFlipTrade.mode.in_(tuple(add_to_base)),
                                                        PumpFlipTrade.status == "OPEN")).scalars().all():
            key = (add_to_base[a.mode], a.symbol, a.signal_ts)
            if key in seen:
                continue
            b = db.execute(select(PumpFlipTrade).where(
                PumpFlipTrade.mode == key[0], PumpFlipTrade.symbol == a.symbol, PumpFlipTrade.side == "SHORT",
                PumpFlipTrade.signal_ts == a.signal_ts)).scalars().first()
            if b is not None:
                bases.append(b)
                seen.add(key)
        stat["bases"] = len(bases)
        lines: list[str] = []
        banned = False                                   # 차단 중엔 새 조회만 멈추고, 네트워크가 필요 없는 청산은 계속
        for b in bases:
            add_mode = BASE_TO_ADD[b.mode]
            row_lines: list[str] = []                    # 커밋이 성공한 뒤에만 알림·집계에 넣는다 (Gemini 심판: 롤백된 건 허위 알림 방지)
            row_stat = {"added": 0, "closed": 0, "voided": 0}
            try:
                add = db.execute(select(PumpFlipTrade).where(
                    PumpFlipTrade.mode == add_mode, PumpFlipTrade.symbol == b.symbol, PumpFlipTrade.side == "SHORT",
                    PumpFlipTrade.signal_ts == b.signal_ts)).scalars().first()
                if add is None:
                    if banned:
                        continue
                    until = _ms(b.closed_at) if b.status == "CLOSED" else now
                    closes = _closes_1h(fetch, b.symbol, int(b.entry_ts), until, now)
                    hit = find_add(float(b.entry_price), float(b.sl_price), closes, int(b.entry_ts), until, trig)
                    if hit is None:
                        continue
                    t, c = hit
                    add = PumpFlipTrade(mode=add_mode, symbol=b.symbol, side="SHORT", signal_ts=b.signal_ts, entry_ts=t,
                                        entry_price=Decimal(str(c)), sl_price=b.sl_price, tp_price=b.tp_price, hi7=b.hi7,
                                        prior_pump=b.prior_pump, status="OPEN", opened_at=W._dt(t))
                    with db.begin_nested():
                        db.add(add)
                    row_stat["added"] += 1
                    row_lines.append(f"🧪[그림자·추가] 🔴 SHORT {b.symbol} 추가 진입 {c:.6g} (1차 {float(b.entry_price):.6g} 대비 "
                                 f"+{(c / float(b.entry_price) - 1) * 100:.1f}%) · 2배 200 / 3배 300 가정")
                if add.status == "OPEN" and b.status == "CLOSED" and b.exit_price is not None:
                    if b.closed_at is not None and int(add.entry_ts) > _ms(b.closed_at):
                        # 1차 청산 기록이 늦게 들어와 이미 끝난 1차에 붙은 추가 = 무효 (/duel 감사)
                        db.delete(add)
                        db.commit()
                        stat["voided"] = stat.get("voided", 0) + 1
                        continue
                    roi = PF.roi_pct("SHORT", float(add.entry_price), float(b.exit_price), 2)
                    add.status, add.exit_price, add.exit_reason = "CLOSED", b.exit_price, b.exit_reason
                    add.roi_pct, add.closed_at = Decimal(str(roi)), b.closed_at
                    row_stat["closed"] += 1
                    row_lines.append(f"🧪[그림자·추가] SHORT {b.symbol} {b.exit_reason} {float(b.exit_price):.6g} · 추가분 증거금 대비 "
                                 f"{roi:+.1f}% (2배 {roi * 2:+.0f} / 3배 {roi * 3:+.0f} USDT)")
                db.commit()
                stat["added"] += row_stat["added"]
                stat["closed"] += row_stat["closed"]
                lines.extend(row_lines)
            except W.Banned:
                db.rollback()
                banned = True
                stat["skipped"] = "ip_ban_mid"
            except Exception as e:                       # noqa: BLE001 — 한 종목 실패는 다음 종목을 막지 않는다
                db.rollback()
                logger.warning("[pumpflip-add] %s 건너뜀: %s", b.symbol, type(e).__name__)
        if tg and lines:
            try:
                from app.services.notification_service import NotificationService
                NotificationService(db).send_system_alert(title="🧪 급등 정점 SHORT 한 번 추가 (그림자 · 주문 없음)",
                                                          body="\n".join(lines))
                db.commit()
            except Exception as e:                       # noqa: BLE001
                logger.warning("[pumpflip-add] 텔레그램 실패: %s", type(e).__name__)
    try:
        from app.core.redis_client import get_redis_client
        get_redis_client().setex("pumpflip_add:last", 3 * 86_400, json.dumps({"at": W._now_ms(), **stat}))
    except Exception:                                    # noqa: BLE001
        pass
    return stat
