"""👥 Fix 594 (2026-12-26 사장님 「서브계정만 진입하는 기능 개발하고 시험해줘」) — 주 계정이 **증거금 부족**으로 1번에 못 들어갈 때 서브계정만 진입.

보통 복제(copy_orders)는 주 계정 1차 주문이 나간 뒤에만 돈다. 여기서는 주 계정이 주문 없이 멈춘 것이 확인된 뒤 open_live 가 부른다.
자식 행은 복제 자식과 같은 모양(copy_parent_id · 비율 자본 · 손절·익절 칸)이고 entry_signal_meta.solo = True 가 다르다
→ 부모가 이미 끝났어도 mirror_close_once 가 닫지 않고, 자기 손절·익절 엔진(그 계정 키)으로만 끝난다.

불변식:
  S1 설정 copy_solo_enabled 가 정확히 "1" 일 때만. 기본·없음·읽기 실패 = 꺼짐 = 지금 동작 그대로.
  S2 주 계정 결과 = stopped(주문 기록·거래소 포지션 없음 확인) + 사유 = 증거금 부족(PreflightCheckFailed)뿐. 결과 불명·다른 관문 거절은 서브도 안 간다.
     전략을 만들 때의 잔액 부족(MarginShortError)도 open_live 가 주 계정 주문 없이 멈춘 부모를 만들어 같은 길로 온다 (Fix 597).
  S3 1번(가족 키 pumpflip)만. 따라 하기 전체 스위치·계정 켜짐·비율·Kill-Switch 는 보통 복제와 같은 판정.
  S4 서브마다 최근 7일 1번 실현 손익 합 ≤ −한도 → 그 계정 제외. 한도 = copy_solo_loss_limit_usdt, 0·없음 = 1번 손실 한도 × 비율. 확인 실패 = 제외.
  S5 서브에 같은 종목·방향의 열린 전략이나 같은 신호(sig_t)의 기록이 있거나, 거래소에 같은 종목·방향 포지션이 있거나 확인 실패 = 제외(사람이 든 포지션과 섞이지 않게).
  S6 주문 결과를 모르는 자식은 멈춤으로 덮지 않는다(auto_entry_start 와 같은 처리) — 대사 워커·사람이 확인.
  S7 한 계정의 실패가 다른 계정을 막지 않고, 예외를 밖으로 던지지 않는다.
"""
from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Callable

from app.services import copy_orders as CO

logger = logging.getLogger(__name__)
FIX = "Fix594"
S_MODE, S_LIMIT = "copy_solo_enabled", "copy_solo_loss_limit_usdt"
META = "solo"
FAM_KEY = "pumpflip"
LOSS_DAYS = 7                     # 1번 손실 차단기 기본 창과 같다
MARGIN_WHY = "PreflightCheckFailed:"
START_CODE = "COPY_SOLO_START_FAILED"


def _setting(db: Any, key: str) -> str | None:
    from app.models.system_setting import SystemSetting
    row = db.get(SystemSetting, key)
    return None if row is None or row.value is None else str(row.value).strip()


def mode_on(db: Any) -> bool:
    try:
        return _setting(db, S_MODE) == "1"
    except Exception:  # noqa: BLE001 — 읽기 실패 = 꺼짐
        return False


def is_solo(si: Any) -> bool:
    m = getattr(si, "entry_signal_meta", None)
    return isinstance(m, dict) and m.get(META) is True


def margin_short(res: str, why: Any) -> bool:
    """S2 — 주문이 안 나간 것이 확인됐고 이유가 증거금 부족인가."""
    return res == "stopped" and str(why or "").startswith(MARGIN_WHY)


def loss_limit(raw: Any, family_limit: Any, ratio: Any) -> float | None:
    """서브 한도 USDT. 설정이 양수면 그 값, 비었거나 0 이면 1번 한도 × 비율. 이상한 값 = None(진입 안 함)."""
    try:
        v = float(raw) if raw not in (None, "") else 0.0
        if v == 0:
            v = float(family_limit) * float(ratio)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and v > 0 else None


def sub_realized(db: Any, account_id: int, *, now: datetime) -> float:
    """그 서브계정의 최근 7일 1번 실현 손익(보통 복제 + 서브만 진입 · 열린 것의 일부 실현도 포함)."""
    from sqlalchemy import func, select
    from app.core.strategy_status import TERMINAL_STATUSES
    from app.models.strategy_instance import StrategyInstance as SI
    from app.services.pump_flip_live import FAM_4H
    ended = func.coalesce(SI.stopped_at, SI.updated_at)
    v = db.execute(select(func.sum(SI.realized_pnl)).where(
        SI.exchange_account_id == account_id, SI.copy_parent_id.is_not(None), SI.entry_signal == FAM_4H.signal,
        SI.status.not_in(tuple(TERMINAL_STATUSES)) | (ended >= now - timedelta(days=LOSS_DAYS)))).scalar()
    return float(v or 0)


class _CopyStart:
    """start_or_stop 이 부르는 start_stage1 을 복제 자식 출처로 — 주 계정에서 이미 통과한 관문을 다시 재지 않는다."""

    def __init__(self, svc: Any):
        self._svc, self.client = svc, svc.client

    def start_stage1(self, sid: int, *, force_market: bool = True):
        return self._svc.start_stage1(sid, origin=CO.COPY_ORIGIN, force_market=force_market)


def _one(db: Any, parent: Any, t: Any, family_limit: Any, make_service: Callable[[dict], Any], now: datetime) -> tuple[bool, str]:
    from sqlalchemy import select
    from app.core.strategy_status import TERMINAL_STATUSES
    from app.models.strategy_instance import StrategyInstance as SI
    from app.services.auto_entry_start import exchange_has_position, start_or_stop
    from app.services.copy_accounts import copy_capital
    if db.execute(select(SI.id).where(SI.copy_parent_id == parent.id, SI.exchange_account_id == t.account_id)).scalar() is not None:
        return False, "이미 있음"
    # 부모가 달라도: 이 계정에 같은 종목·방향 전략이 열려 있거나 같은 신호로 이미 산 적이 있으면 안 간다 (독립 검토 지적)
    sig = (parent.entry_signal_meta or {}).get("sig_t")
    #   「샀다」 = 대기 워커 already_bought 와 같은 기준: 1단계가 나갔거나 아직 안 끝난 것(주문 없이 멈춘 것은 다시 시도할 수 있다)
    for sid, st, stage, sg, meta in db.execute(select(SI.id, SI.status, SI.current_stage, SI.entry_signal, SI.entry_signal_meta).where(
            SI.exchange_account_id == t.account_id, SI.symbol == parent.symbol, SI.side == parent.side)).all():
        if st not in TERMINAL_STATUSES or (int(stage or 0) >= 1 and sig is not None and sg == parent.entry_signal and (meta or {}).get("sig_t") == sig):
            return False, f"같은 종목 전략 #{sid} 이 열려 있거나 같은 신호로 이미 진입"
    lim = loss_limit(_setting(db, S_LIMIT), family_limit, t.ratio)
    if lim is None:
        return False, "손실 한도를 정할 수 없음"
    pnl = sub_realized(db, t.account_id, now=now)
    if pnl <= -lim:
        return False, f"최근 {LOSS_DAYS}일 손실 {pnl:,.0f} — 한도 {lim:,.0f} 도달"
    cap = copy_capital(parent.total_capital, t.ratio)
    if cap is None:
        return False, "금액 계산 실패"
    svc = make_service(CO._keys_for(db, t.account_id))
    if exchange_has_position(svc, parent.symbol, parent.side):
        return False, "같은 포지션이 이미 있거나 확인 실패"
    child = CO.build_child(parent, account_id=t.account_id, ratio=t.ratio, capital=cap, step_size=CO._step_size(db, parent.symbol))
    child.entry_signal_meta = {**(parent.entry_signal_meta or {}), META: True}
    db.add(child)
    db.commit()
    cid = child.id
    res, why = start_or_stop(db, child, t.account_id, code=START_CODE, exec_factory=lambda _db, _acc: _CopyStart(svc))
    if res == "started":
        return True, f"#{cid} 증거금 {cap}"
    kind = "증거금 부족" if margin_short(res, why) else str(why).split(":", 1)[0]       # 예외 원문은 밖으로 싣지 않는다
    return (False, f"#{cid} 진입 못 함({kind})") if res == "stopped" else (True, f"#{cid} 🚨 주문 확인 필요({kind})")


def spawn_solo(db: Any, parent: Any, *, fam_key: str, res: str, why: Any, family_limit: Any,
               make_service: Callable[[dict], Any] | None = None, now: datetime | None = None) -> tuple[bool, str]:
    """(서브가 하나라도 들어갔거나 들어갔을 수 있나, 사람용 한 줄). 대상이 아니면 (False, "")."""
    if fam_key != FAM_KEY or not margin_short(res, why) or not mode_on(db):
        return False, ""
    now = now or datetime.now(timezone.utc)
    if make_service is None:
        from app.services.execution_service import ExecutionService

        def make_service(keys: dict):
            return ExecutionService(db, **keys)
    try:
        if not CO.eligible_parent(db, parent, "auto"):
            return False, "서브만 진입 안 함: 따라 하기가 꺼져 있거나 대상 전략이 아님"
        pid, targets = parent.id, CO.current_targets(db)
    except Exception as e:  # noqa: BLE001
        db.rollback()
        logger.warning("[%s] 대상 판정 실패: %s", FIX, type(e).__name__)
        return False, "서브만 진입 안 함: 대상 확인 실패"
    if not targets:
        return False, "서브만 진입 안 함: 따라 할 서브계정이 없음"
    entered, parts = False, []
    for t in targets:
        try:
            ok, text = _one(db, parent, t, family_limit, make_service, now)
        except Exception as e:  # noqa: BLE001 — 주문은 start_or_stop 안에서만 나가고 그 함수는 던지지 않는다 → 여기는 주문 전
            db.rollback()
            logger.warning("[%s] 부모 #%s 계정 #%s 실패: %s", FIX, pid, t.account_id, type(e).__name__)
            ok, text = False, f"오류 {type(e).__name__}"
        entered = entered or ok
        parts.append(f"계정 #{t.account_id} {text}")
    logger.warning("[%s] 주 계정 #%s 증거금 부족 → 서브만: %s", FIX, pid, " · ".join(parts))
    return entered, ("주 계정 증거금 부족 — 서브만 진입: " if entered else "서브도 진입 못 함: ") + " · ".join(parts)
