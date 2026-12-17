"""⏱ Fix 566 (2026-12-17 사장님 「강제종료 바로 반영 … 문제없을 정도 빠른 강제종료가 필요해 너무 긴것 같아」) — 종료 버튼 뒤 빠른 확정.

전에는 종료 버튼이 미체결 취소·시장가 청산 뒤 STOPPING 으로만 두고, STOPPED 확정은 2분마다 도는 포지션 대조(reconcile)가 했다
(#4681 CLOUSDT: 버튼 10:14:00 → 확정 10:15:40). 이제 버튼 처리 안에서 거래소 포지션을 짧게 몇 번 다시 보고,
그 방향 잔량이 0 이면 대조 작업의 STOPPING→STOPPED 분기와 **똑같이** 확정한다 — 남은 주문 취소 · qty 0 · stopped_at · 감사 이벤트.

안전(바꾸지 않는 것):
  · 잔량이 남았거나 조회가 실패하면 아무것도 바꾸지 않는다 → 옛 경로(대조 작업 2분)가 그대로 맡는다 (고아 포지션 방지).
  · 확정은 「status = STOPPING 일 때만」 조건부 UPDATE 한 문장 — 다른 경로가 먼저 처리했으면 손대지 않는다.
  · 손익 기록은 바꾸지 않는다 — 우리 청산 주문은 emergency_close_position 이 이미 기록한다(대조 작업의 STOPPING 분기와 같음).
대조 작업과 동시에 확정하면 이벤트가 한 줄 더 남을 수 있다(최종 상태는 같음 · 대조 워커 수정은 duel 경로라 이번엔 안 함).
숫자(Claude가 정함): 확인 시점 0.5 · 1.5 · 3.0 초 (최대 약 3초 응답 지연). 설정 키 stop_fast_enabled(기본 1 · 0 = 옛 동작).
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Callable, Iterable

logger = logging.getLogger(__name__)

FIX = "Fix566"
SETTING = "stop_fast_enabled"
CHECK_AT_SEC: tuple[float, ...] = (0.5, 1.5, 3.0)
EVENT = "STOP_FAST_FINALIZE"


def side_left(rows: Iterable[dict] | None, side: str) -> Decimal | None:
    """position_risk 응답에서 그 방향(헤지 LONG/SHORT · 단방향 BOTH) 잔량 절댓값 합.
    목록이 아니거나 · 그 방향 행이 없거나 · positionAmt 가 없거나 유한한 수가 아니면 None(=모름 → 확정 안 함) — 검토 지적 1."""
    if not isinstance(rows, list):
        return None
    left, seen = Decimal("0"), False
    for p in rows:
        if not isinstance(p, dict) or p.get("positionSide") not in ("LONG", "SHORT", "BOTH"):
            return None                                   # 방향을 알 수 없는 행 = 모름 (검토 2회차 지적 1)
        if p.get("positionSide") not in (side, "BOTH"):
            continue
        raw = p.get("positionAmt")
        if raw is None:
            return None
        try:
            amt = Decimal(str(raw))
        except Exception:  # noqa: BLE001
            return None
        if not amt.is_finite():
            return None
        left += abs(amt); seen = True
    return left if seen else None


def enabled(get: Callable[[str], Any] | None) -> bool:
    if get is None:
        return True
    try:
        raw = get(SETTING)
    except Exception:  # noqa: BLE001
        return True
    return str(raw).strip() not in ("0", "false", "False", "off")


def _claim_stopped(db: Any, strategy: Any, now: datetime) -> bool:
    """STOPPING → STOPPED 를 한 문장 조건부 UPDATE 로 — 다른 경로(대조 작업·다른 클릭)와 겨뤄도 한쪽만 이긴다(검토 지적 2)."""
    from app.models.strategy_instance import StrategyInstance as SI
    n = (db.query(SI).filter(SI.id == strategy.id, SI.status == "STOPPING")
         .update({SI.status: "STOPPED", SI.current_position_qty: Decimal("0"), SI.stopped_at: now}, synchronize_session=False))
    return n == 1


def finalize_if_flat(db: Any, client: Any, strategy: Any, *, sleep: Callable[[float], None] = time.sleep,
                     clock: Callable[[], float] = time.monotonic, check_at: tuple[float, ...] = CHECK_AT_SEC,
                     claim: Callable[[Any, Any, datetime], bool] | None = None) -> bool:
    """STOPPING 전략의 거래소 잔량이 0 으로 확인되면 STOPPED 로 확정하고 True. 그 밖엔 아무것도 바꾸지 않고 False."""
    t0 = clock()
    for at in check_at:
        left_wait = at - (clock() - t0)            # 실제 경과 시간 기준(검토 지적 3)
        if left_wait > 0:
            sleep(left_wait)
        try:
            left = side_left(client.get_position_risk(symbol=strategy.symbol), strategy.side)
        except Exception as e:  # noqa: BLE001
            logger.info("[Fix566] #%s 포지션 조회 실패 — 대조 작업에 맡김: %s", getattr(strategy, "id", "?"), e)
            return False
        if left is None:
            return False
        if left == 0:
            break
    else:
        return False
    waited = round(clock() - t0, 2)
    db.refresh(strategy)
    if strategy.status != "STOPPING":                     # 다른 경로가 이미 처리 → 주문도 건드리지 않음
        return False
    try:
        client.cancel_all_orders(symbol=strategy.symbol)      # 대조 작업과 같은 순서 — 확정 전에 미체결 잔재 제거
    except Exception as e:  # noqa: BLE001
        logger.info("[Fix566] #%s 주문 취소 실패 — 확정 안 함(대조 작업에 맡김): %s", strategy.id, e)   # 검토 2회차 지적 2
        return False
    now = datetime.now(timezone.utc)
    if not (claim or _claim_stopped)(db, strategy, now):
        db.rollback()
        return False
    from app.models.risk_event import RiskEvent
    db.add(RiskEvent(
        strategy_instance_id=strategy.id, event_type=EVENT, severity="INFO",
        title="⏱ 종료 버튼 뒤 빠른 확정 (거래소 잔량 0 — STOPPED)",
        message=f"{strategy.symbol} {strategy.side} — 종료 버튼 뒤 {waited:.1f}초 안에 거래소 잔량 0 확인 → STOPPED (Fix 566).",
        event_payload={"strategy_id": strategy.id, "old_status": "STOPPING", "waited_sec": waited, "fix": FIX},
    ))
    db.commit()
    db.refresh(strategy)
    return True
