"""Strategies — lifecycle 액션 (margin/position 추가 + stop/force-stop/delete/restore).

전략 종료 / 보관 / 복원 + ad-hoc 마진/포지션 추가 endpoint 모음.
2026-05-14 Phase 4 split: 기존 strategies.py 에서 분리.
"""
from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from datetime import datetime, timezone

from app.api.deps import get_current_user_id, get_db
from app.core.crypto import decrypt_text
from app.core.strategy_status import MANUAL_CLEANUP_REQUIRED, TERMINAL_STATUSES
from app.models.risk_event import RiskEvent
from app.repositories.exchange_account_repository import ExchangeAccountRepository
from app.repositories.strategy_repository import StrategyRepository
from app.schemas.strategy import StrategyActionResponse, StrategyStopRequest
from app.services.execution_service import EmergencyCloseInProgress, ExecutionService, PreflightCheckFailed

router = APIRouter(prefix="/strategies", tags=["strategies"])


class AddMarginRequest(BaseModel):
    amount: Decimal = Field(..., gt=0, description="추가할 증거금 (USDT, 양수). 거래소 ISOLATED 모드 포지션에만 가능.")


@router.post("/{strategy_id}/add-margin", response_model=StrategyActionResponse)
def add_margin_to_strategy(
    strategy_id: int,
    payload: AddMarginRequest,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
) -> StrategyActionResponse:
    """ISOLATED 모드 포지션에 증거금 추가 — 청산가 완화.

    검증:
    - strategy 존재 + 본인 소유
    - 포지션 보유 (qty != 0)
    - amount > 0 (Pydantic 가드)
    - 거래소 마진 모드가 CROSS 면 -4046 거절 (친절 에러 메시지)
    """
    strategy = StrategyRepository(db).get_strategy(strategy_id)
    if not strategy or strategy.user_id != user_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="⚠️ 전략을 찾을 수 없거나 본인 소유가 아닙니다.")
    account = ExchangeAccountRepository(db).get(strategy.exchange_account_id)
    if not account:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="⚠️ 거래소 계정이 삭제됐거나 본인 소유가 아닙니다. 「💼 계정」 모달에서 확인하세요.")
    try:
        execution_service = ExecutionService(
            db,
            api_key=decrypt_text(account.api_key_enc),
            api_secret=decrypt_text(account.api_secret_enc),
            is_testnet=account.is_testnet,
        )
        execution_service.add_position_margin(strategy.id, amount=payload.amount)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e
    # 2026-06-03 (사장님 사상 정확 구현 — LABUSDT #16 -210 USDT 미보호 사고):
    # 「💰 증거금 추가」 = 청산가 늦추기 위한 사장님 노력.
    # → strategy.total_capital 도 자동 증가 → SL 임계 / reserved / 모든 안전망 자동 갱신.
    # 이전: total_capital 갱신 X → SL 한도 옛값 유지 → 한도 도달 시 실손실 한도 훨씬 초과 가능.
    # 이제: total_capital += amount → SL 한도 = (old + amount) × sl_pct / 100 / lev 자동 적용.
    prev_capital = Decimal(str(strategy.total_capital or 0))
    strategy.total_capital = prev_capital + payload.amount
    db.commit()
    db.refresh(strategy)
    # 2026-05-06 (사용자 요청): 증거금 추가 시 텔레그램 알림 발송.
    try:
        from app.services.notification_service import NotificationService
        NotificationService(db).send_margin_added_alert(
            strategy_instance_id=strategy.id,
            symbol=strategy.symbol,
            side=strategy.side,
            amount=payload.amount,
        )
    except Exception:
        # 알림 실패는 본 작업 성공에 영향 X (silent fail, NotificationService 자체에서 SENT/FAILED 기록)
        pass
    return StrategyActionResponse(
        strategy_id=strategy.id,
        status=strategy.status,
        message=f"증거금 {payload.amount} USDT 추가 완료. 거래소에서 새 청산가 확인.",
    )


# 2026-05-04 (사용자 요청): 「💉 포지션 추가」 — 자유 금액 즉시 진입 (시장가 또는 지정가).
# 🌟 2026-07-01 사장님 헌법 51 (옵션 A!): mode 파라미터 추가!
# - "preserve" = 청산 방지 모드: 평단 + qty + total_capital 갱신, TP/SL 유지!
# - "reset" = 신 진입 모드: 평단 + qty + total_capital 갱신 + TP/SL 초기화 (TP1 부터!)
class AddPositionRequest(BaseModel):
    amount_usdt: Decimal = Field(..., gt=0, description="추가할 자본 (USDT, margin). qty = amount × leverage / price.")
    order_type: str = Field(..., description="MARKET 또는 LIMIT")
    limit_price: Decimal | None = Field(None, gt=0, description="LIMIT 주문일 때 지정가 (양수). MARKET 이면 무시.")
    mode: str = Field(
        default="reset",
        description=(
            "'preserve' = 청산 방지 (평단만 개선, TP/SL 유지). "
            "'reset' = 신 진입 (TP1 부터 다시!) — 사장님 사상 default!"
        ),
    )


@router.post("/{strategy_id}/add-position", response_model=StrategyActionResponse)
def add_position_to_strategy(
    strategy_id: int,
    payload: AddPositionRequest,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
) -> StrategyActionResponse:
    """ad-hoc 포지션 추가 — 사용자가 입력한 USDT 금액을 시장가/지정가로 즉시 진입.

    증거금 추가 (마진만 늘림) 와 다름: qty 도 늘어남 + 평단 갱신 + invested_capital 증가.

    검증:
    - 본인 소유 strategy
    - kill-switch 미발동
    - amount_usdt > 0 (Pydantic 가드)
    - order_type ∈ {MARKET, LIMIT}
    - LIMIT 면 limit_price 필수
    """
    strategy = StrategyRepository(db).get_strategy(strategy_id)
    if not strategy or strategy.user_id != user_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="⚠️ 전략을 찾을 수 없거나 본인 소유가 아닙니다.")
    account = ExchangeAccountRepository(db).get(strategy.exchange_account_id)
    if not account:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="⚠️ 거래소 계정이 삭제됐거나 본인 소유가 아닙니다. 「💼 계정」 모달에서 확인하세요.")
    try:
        execution_service = ExecutionService(
            db,
            api_key=decrypt_text(account.api_key_enc),
            api_secret=decrypt_text(account.api_secret_enc),
            is_testnet=account.is_testnet,
        )
        _avg_before = strategy.avg_entry_price   # 대기열 2①: 추가 **전** 평단 (체결 뒤 스트림이 평단을 바꾸기 전에 읽는다)
        order = execution_service.add_position_now(
            strategy.id,
            amount_usdt=payload.amount_usdt,
            order_type=payload.order_type,
            limit_price=payload.limit_price,
            mode=payload.mode,  # 🌟 헌법 51: preserve / reset
            origin="manual",  # ⛔ Fix 371: 사람 「💉 포지션 추가」 — 자동매매 중단 중에도 모달로 만든 전략엔 허용
        )
    except PreflightCheckFailed as e:
        # Phase 3: 사전 마진 검증 실패 — 거래소 호출 0, 친절 400 에러.
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Exchange error: {e}") from e
    # 🚨 Fix 396 (2026-09-23): **여기서 total_capital 을 올리지 않는다** (이중 가산 제거).
    #
    # 사장님 AGTUSDT #4564 실측: 시작 600 + MARKET 추가 5회 + 미체결 LIMIT 추가 1회인데
    #   total_capital = 1,700 (= 600 + 5×200 + 1×100). 실제 투입 증거금은 600.75 였다.
    # 원인: 이 줄(2026-06-03)과 `execution_service` Fix 157 이 **같은 금액을 각각** 더했다.
    #   Fix 157 은 「포지션 추가는 total_capital 을 올리지 않는다」는 전제로 쓰였는데,
    #   실제로는 여기서 이미 올리고 있었다 → MARKET 추가마다 2배.
    # 영향: SL 한도 = total_capital / lev × sl_pct → 실제 자본보다 큰 손실을 허용한다
    #   (#4564 = 한도 850 USDT vs 실제 증거금 600). 노출 계산·화면 자본도 과대.
    # 이제 자본 반영은 한 곳: MARKET = `execution_service`(주문 성공 직후),
    #   LIMIT = `stream_service`(**체결된 만큼만**). 「증거금 추가」(add_margin)는 그대로 둔다.
    db.commit()
    db.refresh(strategy)
    order_type_label = payload.order_type.upper()
    # 2026-05-06 (사용자 요청): 포지션 추가 시 텔레그램 알림 발송.
    try:
        from app.services.notification_service import NotificationService
        NotificationService(db).send_position_added_alert(
            strategy_instance_id=strategy.id,
            symbol=strategy.symbol,
            side=strategy.side,
            amount_usdt=payload.amount_usdt,
            order_type=order_type_label,
            qty=order.orig_qty,
            limit_price=payload.limit_price,
        )
    except Exception:
        # 알림 실패는 본 작업 성공에 영향 X
        pass
    # 🛡 대기열 2① (2026-09-12 사장님 승인): 수동 추가에도 추가 뒤 손절 — 스위치 manual_add_after_sl_enabled(기본 0) ·
    #   이익 구간 추가만(손실 구간 추가에 −5 를 걸면 커진 물량이 즉시 손절) · 범위 pyramid_after_add_sl_scope 존중.
    sl_note = ""
    try:
        from app.workers.success_pyramiding_worker import apply_manual_add_sl
        _ref_px = order.avg_price or order.price or payload.limit_price
        _sl_v, _sl_why = apply_manual_add_sl(db, strategy, avg_before=_avg_before, ref_price=_ref_px,
                                             order_type=payload.order_type)
        if _sl_v is not None:
            sl_note = f" 이익 구간 추가 → 추가 뒤 손절 ROI −{_sl_v:g}% 적용."
    except Exception as e:  # noqa: BLE001 — 이미 나간 추가 주문의 응답을 막지 않는다
        import logging
        logging.getLogger(__name__).warning("[Q2①] #%s 수동 추가 뒤 손절 처리 실패 (주문은 정상): %s", strategy.id, e)
    msg = (
        f"포지션 추가 — {order_type_label} 주문 발송됨 (amount={payload.amount_usdt} USDT, qty={order.orig_qty}). "
        f"체결되면 평단/qty 자동 갱신.{sl_note}"
    )
    return StrategyActionResponse(
        strategy_id=strategy.id,
        status=strategy.status,
        message=msg,
    )


class ManualTPRequest(BaseModel):
    percent: Decimal = Field(
        ..., gt=0, le=100,
        description="청산할 비율 (1~100%). 현재 보유 qty 의 N% 시장가 청산.",
    )


@router.post("/{strategy_id}/manual-tp", response_model=StrategyActionResponse)
def manual_take_profit(
    strategy_id: int,
    payload: ManualTPRequest,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
) -> StrategyActionResponse:
    """💰 수동 익절 v2 — 방어적 재작성 (2026-06-06).

    사장님 mainnet 운영 중 손실 발생 후 = 모든 단계 logger.info + 명확 에러 메시지.
    Sentry + backend logs 모두에서 정확 원인 추적 가능.
    """
    import logging
    import traceback
    logger = logging.getLogger(__name__)

    logger.info(
        "[manual-tp] START strategy_id=%s user_id=%s percent=%s",
        strategy_id, user_id, payload.percent,
    )

    # ===== Step 1: Strategy 검증 =====
    strategy = StrategyRepository(db).get_strategy(strategy_id)
    if not strategy or strategy.user_id != user_id:
        logger.warning(
            "[manual-tp] strategy not found or unauthorized strategy_id=%s user_id=%s",
            strategy_id, user_id,
        )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="⚠️ 전략을 찾을 수 없거나 본인 소유가 아닙니다.",
        )

    if strategy.status in TERMINAL_STATUSES:
        logger.warning(
            "[manual-tp] strategy already terminal strategy_id=%s status=%s",
            strategy_id, strategy.status,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"⚠️ 종료된 strategy (status={strategy.status}) 수동 익절 불가",
        )

    current_qty = abs(Decimal(str(strategy.current_position_qty or 0)))
    if current_qty <= 0:
        logger.warning(
            "[manual-tp] no position strategy_id=%s current_qty=%s",
            strategy_id, current_qty,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="⚠️ 보유 포지션 없음 — 수동 익절 불가",
        )

    logger.info(
        "[manual-tp] strategy validated id=%s symbol=%s side=%s qty=%s status=%s",
        strategy.id, strategy.symbol, strategy.side, current_qty, strategy.status,
    )

    # ===== Step 2: Symbol step_size 조회 =====
    from app.models.symbol import Symbol
    from sqlalchemy import select as _sa_select
    sym = db.execute(_sa_select(Symbol).where(Symbol.symbol == strategy.symbol)).scalars().first()
    if not sym:
        logger.error(
            "[manual-tp] Symbol not found in DB strategy_id=%s symbol=%s",
            strategy_id, strategy.symbol,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"⚠️ Symbol meta 없음 ({strategy.symbol}) — symbol_sync 필요",
        )
    if not sym.step_size or sym.step_size <= 0:
        logger.warning(
            "[manual-tp] Symbol.step_size invalid symbol=%s step_size=%s — fallback 0.001",
            strategy.symbol, sym.step_size,
        )
        step = Decimal("0.001")
    else:
        step = Decimal(str(sym.step_size))

    logger.info(
        "[manual-tp] step_size resolved symbol=%s step=%s",
        strategy.symbol, step,
    )

    # ===== Step 3: target_qty 계산 + flooring =====
    raw_qty = (current_qty * payload.percent / Decimal("100"))
    target_qty = (raw_qty // step) * step
    if target_qty <= 0 and current_qty >= step:
        target_qty = step
        logger.info("[manual-tp] target_qty 0 → fallback to min step=%s", step)
    if target_qty <= 0:
        logger.warning(
            "[manual-tp] target_qty 0 after floor percent=%s current_qty=%s step=%s",
            payload.percent, current_qty, step,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"⚠️ 청산 수량 0 (percent={payload.percent}% × current={current_qty} = step {step} 미만)",
        )

    logger.info(
        "[manual-tp] target_qty calculated raw=%s step=%s target=%s",
        raw_qty, step, target_qty,
    )

    # ===== Step 4: Account 조회 + decrypt =====
    account = ExchangeAccountRepository(db).get(strategy.exchange_account_id)
    if not account:
        logger.error(
            "[manual-tp] account not found strategy_id=%s exchange_account_id=%s",
            strategy_id, strategy.exchange_account_id,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"⚠️ 거래소 계정 없음 (id={strategy.exchange_account_id})",
        )

    try:
        api_key = decrypt_text(account.api_key_enc)
        api_secret = decrypt_text(account.api_secret_enc)
    except Exception as e:
        logger.error(
            "[manual-tp] decrypt failed account_id=%s err=%s",
            account.id, e,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"⚠️ API key 복호화 실패: {e} — ENCRYPTION_KEY 확인 필요",
        )

    logger.info(
        "[manual-tp] account validated id=%s testnet=%s",
        account.id, account.is_testnet,
    )

    # ===== Step 5: ExecutionService.emergency_close_position 호출 =====
    try:
        execution = ExecutionService(
            db,
            api_key=api_key,
            api_secret=api_secret,
            is_testnet=account.is_testnet,
        )
        logger.info(
            "[manual-tp] calling emergency_close_position strategy_id=%s qty=%s",
            strategy_id, target_qty,
        )
        close_order = execution.emergency_close_position(
            strategy.id, quantity=target_qty, purpose="human",   # Fix 492b: 사장님 수동 익절
        )
        # 2026-06-06 강화: close_order 필드 명시적 logging — Sentry/log 즉시 확인
        # Sub-Account 권한/잔액/precision 등 silent 실패 추적 핵심
        logger.info(
            "[manual-tp] emergency_close_position SUCCESS strategy_id=%s "
            "order_db_id=%s exchange_order_id=%s status=%s executed_qty=%s avg_price=%s",
            strategy_id,
            close_order.id if close_order else None,
            close_order.exchange_order_id if close_order else None,
            close_order.status if close_order else None,
            close_order.executed_qty if close_order else None,
            close_order.avg_price if close_order else None,
        )
    except EmergencyCloseInProgress:
        logger.warning(
            "[manual-tp] EmergencyCloseInProgress strategy_id=%s (다른 청산 진행 중)",
            strategy_id,
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="⚠️ 다른 청산 진행 중 — 5초 후 재시도",
        )
    except PreflightCheckFailed as e:
        logger.warning(
            "[manual-tp] PreflightCheckFailed strategy_id=%s err=%s",
            strategy_id, e,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"⚠️ 사전 검증 실패: {e}",
        )
    except ValueError as e:
        # emergency_close_position 내부 ValueError (예: actual_position == 0)
        logger.warning(
            "[manual-tp] ValueError from emergency_close strategy_id=%s err=%s",
            strategy_id, e,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"⚠️ 청산 거부: {e}",
        )
    except Exception as e:
        # 모든 예외 = full traceback logger + Sentry 자동 capture
        logger.exception(
            "[manual-tp] UNEXPECTED ERROR strategy_id=%s qty=%s err=%s",
            strategy_id, target_qty, e,
        )
        err_type = type(e).__name__
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"⚠️ 청산 실패 ({err_type}): {e}",
        )

    # 🚨 2026-06-06 critical fix (사장님 사상 PR #56 대칭):
    # PR #56 = 증거금/포지션 추가 시 total_capital 자동 합산 (✅ 구현).
    # 그러나 = 청산 시 total_capital 차감 = 미구현 (silent bug!) → 사장님 운용 가용 잔액 음수.
    #
    # 사장님 사상 명시 (2026-06-06):
    #   "포지션 2760에 10%면 276이고 남은 포지션이 약 2500 정도 되는데 여기서 25%면 650 정도"
    #   "둘을 합하면 약 900 정도 잔고에 남아야 해"
    #
    # = 수동 익절 = 사장님 자본 회수 → total_capital 즉시 차감 필수!
    #
    # 차감 공식 (사장님 의도 정확):
    #   new_total_capital = old_total_capital × (1 - percent/100)
    #
    # 예: total_capital 2,760 USDT
    #   10% 익절 → 2,760 × 0.9  = 2,484 (회수 276)
    #   25% 익절 → 2,484 × 0.75 = 1,863 (회수 621)
    #   합계 회수 = 897 USDT → 사장님 의도 정확!
    #
    # 효과:
    # - 예약 (reserved_for_strategies) 즉시 감소 = 운용 가용 정확
    # - 사장님 수동 정리 노력 = 시스템 즉시 인식
    # - 사장님 사상 PR #56 대칭 회복 (추가 + 청산 양방향)
    old_total_capital = Decimal(str(strategy.total_capital or 0))
    if old_total_capital > 0:
        new_total_capital = old_total_capital * (Decimal("100") - payload.percent) / Decimal("100")
        strategy.total_capital = new_total_capital
        logger.info(
            "[manual-tp] total_capital deducted strategy_id=%s old=%s percent=%s new=%s recovered=%s",
            strategy_id, old_total_capital, payload.percent, new_total_capital,
            (old_total_capital - new_total_capital),
        )

    # 2026-06-05 사장님 보호 안전장치 (옵션 B):
    # 수동 청산 후 1시간 동안 = 다음 자동 TP 발동 시 = qty_based 만 사용 (capital_based skip)
    # 이유: 잔여 qty 가 작을 때 (수동 청산 80%+ 후) = capital_based 초과 시 자동 전체 청산
    # → 사장님 "잔여 유지" 의도 보호. 1h 후 자동 만료 = PR #88 정상 로직 복귀.
    try:
        from app.core.redis_client import get_redis_client
        redis = get_redis_client()
        redis.setex(
            f"manual_tp_protect:strategy:{strategy.id}",
            3600,  # 1 hour TTL
            f"percent={payload.percent},ts={datetime.now(timezone.utc).isoformat()}",
        )
    except Exception:
        # Redis 실패 시 = audit log + 청산 진행 (보호 없음, 다만 청산은 성공)
        pass

    # Audit log (RiskEvent — 「최근 활동」 카드에도 표시됨)
    db.add(RiskEvent(
        strategy_instance_id=strategy.id,
        event_type="MANUAL_TP",
        severity="INFO",
        title=f"💰 수동 익절 ({payload.percent}%) — {strategy.symbol} {strategy.side}",
        message=(
            f"사장님 수동 익절 진행. "
            f"보유 {current_qty:.4f} qty 중 {payload.percent}% = {target_qty:.4f} qty 시장가 청산. "
            f"※ 1시간 동안 다음 자동 TP = qty 기준만 적용 (잔여 보호, PR #88 capital 기준 일시 skip)."
        ),
        event_payload={
            "percent": str(payload.percent),
            "target_qty": str(target_qty),
            "current_qty_before": str(current_qty),
            # 🚨 2026-06-06 critical fix: close_order = SQLAlchemy `Order` model 객체,
            # dict 가 아님. 이전엔 `close_order.get("orderId")` 호출 시 AttributeError
            # 발생 → audit log try-block 밖에서 unhandled exception → 사장님 UI 「청산 실패」
            # 표시 (거래소는 이미 청산됨, silent partial 사고).
            # 정확: close_order.id (DB row id) + close_order.exchange_order_id (Binance orderId)
            "close_order_db_id": close_order.id if close_order else None,
            "close_order_exchange_id": (
                str(close_order.exchange_order_id)
                if close_order and close_order.exchange_order_id
                else None
            ),
            "close_order_status": close_order.status if close_order else None,
            "close_order_executed_qty": (
                str(close_order.executed_qty)
                if close_order and close_order.executed_qty is not None
                else None
            ),
            "close_order_avg_price": (
                str(close_order.avg_price)
                if close_order and close_order.avg_price is not None
                else None
            ),
            "manual_tp_protect_until": (datetime.now(timezone.utc).timestamp() + 3600),
        },
    ))
    db.commit()

    # 2026-06-06 강화: 응답에 = 실제 체결 정보 포함 (사장님 즉시 검증 가능).
    # 이전엔 "Telegram 알림 확인" 만 → 사장님이 = 진짜 청산 됐는지 즉시 모름.
    # 신규: order_id + executed_qty + status 직접 표시 → UI 토스트에서 즉시 인지.
    exchange_oid = (
        close_order.exchange_order_id if close_order and close_order.exchange_order_id else "—"
    )
    exec_qty = (
        close_order.executed_qty if close_order and close_order.executed_qty is not None else "—"
    )
    avg_px = (
        close_order.avg_price if close_order and close_order.avg_price is not None else "—"
    )
    return StrategyActionResponse(
        strategy_id=strategy.id,
        status=strategy.status,
        message=(
            f"💰 수동 익절 완료 — {payload.percent}% ({target_qty:.4f} / {current_qty:.4f}) "
            f"청산 발송. Binance #{exchange_oid} status={close_order.status if close_order else '?'} "
            f"체결={exec_qty} @ {avg_px}. "
            f"※ 1h 보호 활성 (다음 자동 TP = qty 기준만)."
        ),
    )


@router.post("/{strategy_id}/force-stop", response_model=StrategyActionResponse)
def force_stop_strategy(
    strategy_id: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
) -> StrategyActionResponse:
    """거래소 호출 없이 DB 상에서만 전략을 STOPPED 로 마킹한다.

    사용 사례:
    - 거래소 API 키가 깨져서 일반 /stop 이 실패하는 고립 전략
    - 미체결 주문이 이미 거래소에서 사라진(만료/수동취소) 후 DB 만 남은 전략
    - 테스트/실험용 미사용 strategy 정리

    포지션이 거래소에 남아있을 수 있으니 운영자가 직접 확인 후 사용 권장.

    🚨 2026-07-02 사장님 v55: STOPPED 마킹 전 = cancel_all_orders 시도!
    = orphan LIMIT 잔재 = 자본 lock 영구 차단!
    """
    strategy = StrategyRepository(db).get_strategy(strategy_id)
    if not strategy or strategy.user_id != user_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="⚠️ 전략을 찾을 수 없거나 본인 소유가 아닙니다.")
    # 🚨 v55: force_stop 이라도 = cancel_all_orders 시도 (best-effort!)
    try:
        account = ExchangeAccountRepository(db).get(strategy.exchange_account_id)
        if account:
            execution_service = ExecutionService(
                db,
                api_key=decrypt_text(account.api_key_enc),
                api_secret=decrypt_text(account.api_secret_enc),
                is_testnet=account.is_testnet,
            )
            execution_service.client.cancel_all_orders(symbol=strategy.symbol)
    except Exception:
        # force_stop 특성상 = 실패해도 계속 (= 사장님 명시 = 거래소 X 시도)
        pass
    strategy.status = "STOPPED"
    strategy.reentry_ready = False
    # 좀비 방지 (2026-05-03): force-stop 시에도 qty=0 보장 — UI/통계 잔재 방지.
    # 실제 거래소 포지션은 운영자가 직접 정리해야 함 (force-stop 본 의도).
    from decimal import Decimal as _D
    strategy.current_position_qty = _D("0")
    if not strategy.stopped_at:
        from datetime import datetime as _dt, timezone as _tz
        strategy.stopped_at = _dt.now(_tz.utc)
    db.commit()
    db.refresh(strategy)
    return StrategyActionResponse(
        strategy_id=strategy.id,
        status=strategy.status,
        message="DB 상에서만 STOPPED + qty=0 마킹됨 (거래소 호출 없음 — 거래소 잔재는 운영자가 직접 확인)",
    )


@router.delete("/{strategy_id}", response_model=StrategyActionResponse)
def delete_strategy(
    strategy_id: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
) -> StrategyActionResponse:
    """종료된 전략을 archive (soft delete) 한다 — DB row 보존.

    UX #17 (2026-04-29): 시작 실패한 전략 (-4164 등) 이 STOPPED 상태로
    "수동 종료" 표시되어 대시보드에 쌓이는 문제.

    2026-05-06 (사용자 #96 사례 — cascade hard delete 로 +867 USDT
    realized_pnl 누락 — soft delete 로 변경):
    - 한 번도 체결 안 한 전략 (current_stage=0): archive (UI 숨김 가능)
    - 1단계 이상 체결된 전략: archive (realized_pnl 통계 보존됨)
    - 어느 경우든 row + orders 보존 → realized_pnl 합계 정확성 유지

    안전장치:
    - 종료 상태가 아니면 거절 (활성 전략 archive 방지)
    - 이미 archived 면 noop (idempotent)
    """
    from datetime import datetime as _dt
    from datetime import timezone as _tz
    strategy = StrategyRepository(db).get_strategy(strategy_id)
    if not strategy or strategy.user_id != user_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="⚠️ 전략을 찾을 수 없거나 본인 소유가 아닙니다.")

    # 2026-05-04: 공통 TERMINAL_STATUSES 사용 (이전엔 inline set 이라 다른 곳과 drift).
    if strategy.status not in TERMINAL_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"활성 전략은 삭제 불가. 먼저 종료(/stop)하세요. 현재 status={strategy.status}",
        )

    # 이미 archived → idempotent
    if getattr(strategy, "is_archived", False):
        return StrategyActionResponse(
            strategy_id=strategy.id,
            status="ARCHIVED",
            message=f"전략 #{strategy.id} 는 이미 archive 상태입니다.",
        )

    # 2026-05-06 fix (#96 사례): hard delete → soft delete.
    # row + orders 보존 → /admin/stats 의 realized_pnl 합계가 거래소 history 일치.
    sid = strategy.id
    had_position = (strategy.current_stage or 0) > 0 or (
        strategy.avg_entry_price and Decimal(str(strategy.avg_entry_price)) > 0
    )
    realized = Decimal(str(strategy.realized_pnl or 0))

    # 2026-05-15 fix (사용자 #33 AVAAIUSDT + #41 ESPORTSUSDT 좀비 사례):
    # archive 시 latest position 의 qty 가 0 이 아니면 (force-stop 후 또는 외부 청산 누락)
    # 거래소에 잔량이 남아있을 가능성 높음 → CRITICAL RiskEvent + WARN 메시지.
    # archive 자체는 진행 (운영자 판단 존중) — 단 사후 알림 보장.
    from app.models.position import Position
    from app.models.risk_event import RiskEvent
    from sqlalchemy import select as sa_select
    latest_pos = db.execute(
        sa_select(Position)
        .where(Position.strategy_instance_id == strategy.id)
        .order_by(Position.id.desc())
        .limit(1)
    ).scalar_one_or_none()
    suspected_orphan = False
    suspected_qty = None
    if latest_pos and latest_pos.position_amt is not None:
        try:
            suspected_qty = abs(Decimal(str(latest_pos.position_amt)))
            if suspected_qty > 0:
                suspected_orphan = True
        except Exception:
            pass

    strategy.is_archived = True
    strategy.archived_at = _dt.now(_tz.utc)

    if suspected_orphan:
        db.add(RiskEvent(
            strategy_instance_id=strategy.id,
            event_type="ARCHIVE_WITH_NONZERO_POSITION",
            severity="CRITICAL",
            title=f"🚨 전략 #{sid} archive 시 거래소 잔량 의심 ({suspected_qty})",
            message=(
                f"{strategy.symbol} {strategy.side} 전략 #{sid} archive 처리됐으나 "
                f"마지막 position snapshot 의 qty 가 {suspected_qty} (≠ 0). "
                f"거래소에 좀비 포지션 가능성 — 직접 확인/수동 청산 권장. "
                f"force-stop 후 archive 한 경우 자주 발생 (force-stop 은 DB qty=0 만 마킹)."
            ),
            event_payload={
                "strategy_id": sid,
                "symbol": strategy.symbol,
                "side": strategy.side,
                "last_known_position_amt": str(suspected_qty),
                "snapshot_id": latest_pos.id,
            },
        ))

    db.commit()

    if suspected_orphan:
        msg = (
            f"⚠️ 전략 #{sid} 보관 처리됨 (DB row + orders 보존). "
            f"마지막 snapshot qty={suspected_qty} → 거래소 잔량 가능성 높음. "
            f"CRITICAL 알림 발송됨 — 거래소에서 직접 청산 확인 필요."
        )
    elif had_position:
        msg = (
            f"전략 #{sid} 보관 처리됨 (DB row + orders 보존, UI 숨김). "
            f"realized_pnl {realized:+.4f} USDT 통계 합계에 유지됨."
        )
    else:
        msg = f"전략 #{sid} 보관 처리됨 (포지션 미진입, audit log 보존)."
    return StrategyActionResponse(
        strategy_id=sid,
        status="ARCHIVED",
        message=msg,
    )


@router.post("/{strategy_id}/restore", response_model=StrategyActionResponse)
def restore_strategy(
    strategy_id: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
) -> StrategyActionResponse:
    """archived 된 strategy 를 복원 (is_archived → false). 2026-05-06 (C-full Step 2).

    DELETE 가 archive 로 변경됐으니 (PR #7), 실수로 archive 한 경우 되돌리기.
    archived 가 아닌 strategy 는 noop (idempotent). 복원 후 status 그대로 유지 —
    여전히 종료 상태 (STOPPED/COMPLETED/등). 사용자가 「🔄 다시 시작」 으로 새 progression
    시작 가능.
    """
    strategy = StrategyRepository(db).get_strategy(strategy_id)
    if not strategy or strategy.user_id != user_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="⚠️ 전략을 찾을 수 없거나 본인 소유가 아닙니다.")

    if not getattr(strategy, "is_archived", False):
        return StrategyActionResponse(
            strategy_id=strategy.id,
            status=strategy.status,
            message=f"전략 #{strategy.id} 는 archive 상태가 아닙니다 (이미 활성/UI 표시 중).",
        )

    strategy.is_archived = False
    strategy.archived_at = None
    db.commit()
    return StrategyActionResponse(
        strategy_id=strategy.id,
        status=strategy.status,
        message=(
            f"전략 #{strategy.id} 복원 완료 — UI 목록에 다시 표시. status={strategy.status} "
            "그대로. 「🔄 다시 시작」 으로 새 progression 시작 가능."
        ),
    )


def _fast_stop(db: Session, execution_service: ExecutionService, strategy, message: str) -> str:
    """⏱ Fix 566: 종료 버튼 뒤 거래소 잔량 0 을 몇 초 안에 확인하면 바로 STOPPED. 실패·잔량 있음 = 옛 경로(대조 작업 2분)."""
    try:
        from app.services import stop_fast
        from app.services.system_settings_service import SystemSettingsService
        if not stop_fast.enabled(SystemSettingsService(db).get):
            return message
        if stop_fast.finalize_if_flat(db, execution_service.client, strategy):
            return message + " · 거래소 잔량 0 확인 → 종료 확정"
    except Exception as e:  # noqa: BLE001 — 빠른 확정 실패는 종료 자체를 막지 않는다
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        message += f" · 빠른 확정 생략({type(e).__name__}) — 2분 안에 대조 작업이 확정"
    return message


@router.post("/{strategy_id}/stop", response_model=StrategyActionResponse)
def stop_strategy(
    strategy_id: int,
    payload: StrategyStopRequest,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
) -> StrategyActionResponse:
    strategy = StrategyRepository(db).get_strategy(strategy_id)
    if not strategy or strategy.user_id != user_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="⚠️ 전략을 찾을 수 없거나 본인 소유가 아닙니다.")

    from app.services import newpeak_live as NPL
    if strategy.entry_origin == NPL.ORIGIN:   # 🪜 Fix 599: 추가 주문이 나가는 중이면 끝난 뒤 늘어난 수량까지 닫는다(이 가족만)
        def _go() -> StrategyActionResponse:
            db.refresh(strategy)
            return _stop_strategy(strategy, payload, db, full=True)
        return NPL.human_stop(strategy, _go)
    return _stop_strategy(strategy, payload, db)


def _stop_strategy(strategy, payload: StrategyStopRequest, db: Session, *, full: bool = False) -> StrategyActionResponse:
    """full=True → 기록된 수량 대신 거래소 수량 전부를 닫는다."""
    from app.services import newpeak_live as NPL
    # Terminal status guard (2026-05-04 fix):
    # COMPLETED / STOPPED / REENTRY_READY 등 이미 종료된 strategy 에 stop 누르면
    # 무조건 STOPPING 으로 덮어쓰던 버그 → 좀비 발생 (#90 사례).
    # 종료 상태에서는 noop 으로 응답.
    if strategy.status in TERMINAL_STATUSES:
        return StrategyActionResponse(
            strategy_id=strategy.id,
            status=strategy.status,
            message=f"이미 종료된 전략 ({strategy.status}) 입니다. 추가 정지 불필요.",
        )

    account = ExchangeAccountRepository(db).get(strategy.exchange_account_id)
    if not account:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="⚠️ 거래소 계정이 삭제됐거나 본인 소유가 아닙니다. 「💼 계정」 모달에서 확인하세요.")

    execution_service = ExecutionService(
        db,
        api_key=decrypt_text(account.api_key_enc),
        api_secret=decrypt_text(account.api_secret_enc),
        is_testnet=account.is_testnet,
    )

    message = ""
    try:
        if payload.mode == "cancel_only":
            execution_service.client.cancel_all_orders(symbol=strategy.symbol)
            strategy.status = "STOPPING"
            db.commit()
            message = "All open orders cancelled"
            message = _fast_stop(db, execution_service, strategy, message)   # ⏱ Fix 566
        elif payload.mode in {"close_position_market", "emergency_stop"}:
            execution_service.client.cancel_all_orders(symbol=strategy.symbol)
            qty = Decimal(str(strategy.current_position_qty or 0)).copy_abs()
            if full:
                qty = NPL.close_qty(execution_service.client, strategy, qty)
            if qty > 0 or full:
                try:
                    execution_service.emergency_close_position(strategy.id, quantity=qty, purpose="human")   # Fix 492b: 사장님 긴급 종료
                except ValueError as ve:
                    # UX (2026-04-29): Bug #8 fix 가 거래소 포지션 0 일 때 ValueError 를
                    # 던짐 (cleanup 은 이미 완료). 이 경우 502 가 아닌 정상 응답으로 처리.
                    from app.services.execution_service import is_no_position_error   # 🩹 Fix 478
                    if is_no_position_error(ve):
                        db.refresh(strategy)
                        return StrategyActionResponse(
                            strategy_id=strategy.id,
                            status=strategy.status,
                            message=f"이미 청산된 상태였습니다. 미체결 주문 취소 + STOPPED 마킹 완료. ({ve})",
                        )
                    raise
                except EmergencyCloseInProgress:
                    # 2026-05-08 (#120 사례): 같은 전략에 대해 다른 caller (자동 TP/SL,
                    # admin cleanup) 가 이미 청산 중. 중복 발사 방지 — 정상 응답으로 처리.
                    db.refresh(strategy)
                    return StrategyActionResponse(
                        strategy_id=strategy.id,
                        status=strategy.status,
                        message="⚠️ 아직 닫히지 않았습니다 — 다른 주문을 처리하는 중입니다. 1분 뒤 종료를 다시 눌러 주세요." if full
                        else "이미 다른 청산 요청이 처리 중입니다. 5초 후 상태를 다시 확인하세요.",
                    )
            strategy.status = "STOPPING"
            db.commit()
            message = "Position closed at market"
            message = _fast_stop(db, execution_service, strategy, message)   # ⏱ Fix 566
    except HTTPException:
        raise
    except Exception as e:  # pragma: no cover
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Exchange error: {e}") from e

    db.refresh(strategy)
    return StrategyActionResponse(strategy_id=strategy.id, status=strategy.status, message=message)


# ============================================================================
# 2026-05-21 Phase 2 — 수동 청산 처리 완료 ack (사장님 요구)
# ============================================================================
@router.post("/{strategy_id}/acknowledge-manual-cleanup", response_model=StrategyActionResponse)
def acknowledge_manual_cleanup(
    strategy_id: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
) -> StrategyActionResponse:
    """수동 청산 요청 (MANUAL_CLEANUP_REQUIRED) → 사장님 명시적 STOPPED 전환.

    사용 시나리오:
      1. emergency_close 가 거래소에서 거절돼 strategy 가 MANUAL_CLEANUP_REQUIRED 로 전환됨
      2. 사장님이 거래소 UI 에서 직접 포지션 청산 (또는 대시보드 「긴급 종료」 재시도 성공)
      3. 대시보드에서 「✅ 수동 청산 처리 완료」 버튼 클릭 → 본 endpoint 호출
      4. status MANUAL_CLEANUP_REQUIRED → STOPPED 전환 + RiskEvent (감사 추적)

    이전엔 reconcile 이 거래소 포지션 0 보면 자동 STOPPED 처리했지만, 「사장님이 직접
    처리한 건」 vs 「자동 정리된 건」 구분 불가 → 책임 추적 어려움. 본 endpoint 는
    사장님의 명시적 ack 만 STOPPED 전환을 허용함.

    가드:
      - 본인 소유 strategy 만 (user_id 일치)
      - status 가 MANUAL_CLEANUP_REQUIRED 인 경우에만 (다른 status 면 400)
    """
    strategy = StrategyRepository(db).get_strategy(strategy_id)
    if not strategy or strategy.user_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="⚠️ 전략을 찾을 수 없거나 본인 소유가 아닙니다.",
        )
    if strategy.status != MANUAL_CLEANUP_REQUIRED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"⚠️ 수동 청산 처리 가능한 상태가 아닙니다 (현재 status: {strategy.status}). "
                f"MANUAL_CLEANUP_REQUIRED 상태에서만 사용하세요."
            ),
        )

    # ══════════════════════════════════════════════════════════════════
    # 🚨 Fix 170 (2026-08-26): 거래소 확인 없이 「청산 완료」를 확정하고 있었다.
    #
    # 이 endpoint 는 status 를 STOPPED(=TERMINAL) 로 바꾸고 qty=0 을 찍는다.
    # 만약 거래소에 포지션이 실제로 남아 있으면 그 순간 ACTIVE_LIKE 매칭이 사라져
    # **고아 포지션**이 되고, detect_orphan_exchange_positions 가
    # **계정 전체 Kill-Switch** 를 건다 (실제 사고: CLUSDT -0.24 → 전 계정 차단).
    #
    # 게다가 응답 문구는 "reconcile 다음 사이클이 거래소 잔재 포지션 0 을 재확인합니다"
    # 라고 안내하지만 **사실이 아니다** — reconcile 본 루프는 ACTIVE_LIKE 만 돌고
    # STOPPED 는 대상이 아니다. 운영자는 재확인이 된다고 믿게 된다.
    #
    # 정책: 잔량이 남아 있으면 **막는다** (막지 않으면 계정 전체가 잠긴다).
    #       조회 자체가 실패하면 **통과시키되 경고를 남긴다** — 운영자의 명시적
    #       ack 인데 API 장애로 손발을 묶으면 그게 더 해롭다.
    # ══════════════════════════════════════════════════════════════════
    _verify_note = "거래소 확인 안 함"
    try:
        from app.core.crypto import decrypt_text as _dt
        from app.integrations.binance.client import BinanceClient as _BC
        from app.models.exchange_account import ExchangeAccount as _EA
        _acc = db.get(_EA, strategy.exchange_account_id)
        if _acc is None:
            _verify_note = "거래소 계정 없음 = 확인 불가 (통과)"
        else:
            _risk = _BC(
                api_key=_dt(_acc.api_key_enc),
                api_secret=_dt(_acc.api_secret_enc),
                is_testnet=_acc.is_testnet,
            ).get_position_risk(symbol=strategy.symbol)
            if isinstance(_risk, dict):
                _risk = [_risk]
            _left = Decimal("0")
            for _p in (_risk or []):
                if _p.get("positionSide") in (strategy.side, "BOTH"):
                    try:
                        _left += abs(Decimal(str(_p.get("positionAmt") or 0)))
                    except Exception:
                        pass
            if _left > Decimal("0.00000001"):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"⚠️ 거래소에 {strategy.symbol} {strategy.side} 포지션이 아직 "
                        f"{_left} 남아 있습니다.\n\n"
                        "지금 처리 완료로 확정하면 이 포지션이 「고아」가 되어 "
                        "**계정 전체 Kill-Switch** 가 걸리고 모든 신규 진입이 차단됩니다.\n\n"
                        "💡 거래소에서 잔량을 청산한 뒤 다시 눌러주세요 "
                        "(청산 방향 주문은 최소주문금액 제한을 받지 않습니다)."
                    ),
                )
            _verify_note = "거래소 잔량 0 확인됨"
    except HTTPException:
        raise
    except Exception as _ve:
        _verify_note = f"거래소 확인 실패 ({_ve}) — 운영자 ack 로 통과"

    previous_status = strategy.status
    strategy.status = "STOPPED"
    strategy.current_position_qty = Decimal("0")  # 사장님이 거래소에서 청산 완료한 상태
    strategy.stopped_at = datetime.now(timezone.utc)

    # 감사 추적 — 「사장님이 직접 처리 완료 확인」 trail 로그
    db.add(RiskEvent(
        strategy_instance_id=strategy.id,
        event_type="MANUAL_CLEANUP_ACKNOWLEDGED",
        severity="INFO",
        title="✅ 수동 청산 처리 완료 확인 (사장님 ack)",
        message=(
            f"{strategy.symbol} {strategy.side} — 사장님이 거래소에서 직접 청산 후 "
            f"대시보드에서 처리 완료 확인. {previous_status} → STOPPED 전환. "
            f"[Fix170 검증: {_verify_note}]"
        ),
        event_payload={
            "strategy_id": strategy.id,
            "previous_status": previous_status,
            "acknowledged_by_user_id": user_id,
            "exchange_verify": _verify_note,
        },
    ))
    db.commit()
    db.refresh(strategy)
    return StrategyActionResponse(
        strategy_id=strategy.id,
        status=strategy.status,
        message=(
            f"수동 청산 처리 완료 확인됨. STOPPED 전환 + 감사 로그 기록. ({_verify_note})"
            # Fix 170: 옛 문구 "reconcile 다음 사이클이 재확인합니다" 는 사실이 아니었다 —
            # reconcile 본 루프는 ACTIVE_LIKE 만 돌고 STOPPED 는 대상이 아니다.
            # 이제 확정 **전에** 거래소를 직접 확인한다.
        ),
    )
