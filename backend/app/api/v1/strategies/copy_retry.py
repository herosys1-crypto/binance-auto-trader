"""👥 Fix 541 — 거절된 서브계정 복제 「다시 따라 넣기」 (확인 GET · 실행 POST). 판정·주문은 services/copy_retry.py. Fix 572 — 지금 따라 할 서브계정 목록(GET)."""
from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user_id, get_db
from app.schemas.strategy import StrategyActionResponse
from app.services import copy_retry as CR

router = APIRouter(prefix="/strategies", tags=["strategies"])


class CopyRetryRequest(BaseModel):
    expected_capital: Decimal = Field(..., gt=0, description="확인창에서 본 증거금(USDT) — 지금 계산과 다르면 주문하지 않음")


@router.get("/copy/targets")                     # 조각 둘 — /strategies/{strategy_id} 와 겹치지 않는다
def copy_targets_now(db: Session = Depends(get_db), _user_id: int = Depends(get_current_user_id)) -> dict:
    """「서브계정에도 같이 넣기」 칸에 보일 것 — 계정 번호·비율만(키·잔액 없음)."""
    from app.services import copy_orders as CO
    on = CO.mode_on(db)
    return {"enabled": on, "targets": [{"account_id": t.account_id, "ratio": str(t.ratio)} for t in (CO.current_targets(db) if on else [])]}


@router.get("/{strategy_id}/copy-retry")
def copy_retry_check(strategy_id: int, db: Session = Depends(get_db), user_id: int = Depends(get_current_user_id)) -> dict:
    try:
        return CR.check(db, strategy_id, user_id=user_id)
    except CR.CopyRetryRefused as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e)) from e


@router.post("/{strategy_id}/copy-retry", response_model=StrategyActionResponse)
def copy_retry(strategy_id: int, payload: CopyRetryRequest, db: Session = Depends(get_db),
               user_id: int = Depends(get_current_user_id)) -> StrategyActionResponse:
    try:
        r = CR.retry(db, strategy_id, user_id=user_id, expected_capital=payload.expected_capital)
    except CR.CopyRetryRefused as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e)) from e
    except CR.CopyRetryFailed as e:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"주문 실패: {e}") from e
    return StrategyActionResponse(strategy_id=strategy_id, status="STAGE1_OPEN_PENDING",
                                  message=f"계정 #{r['account_id']} 에 시장가 주문을 냈습니다 (자본 {r['capital']} USDT)")
