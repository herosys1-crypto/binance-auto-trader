"""👥 Fix 541 (2026-12-13 사장님 「다시 따라 넣기 버튼 개발해줘」) — 주문이 거절된 서브계정 복제를 사람이 눌러 다시 넣는다.

자동으로는 절대 부르지 않는다(화면 버튼 → API 만). 주문은 처음 복제와 같은 길(start_stage1 origin=copy · 시장가)로 나가서
손절·익절·따라 닫기가 다른 복제와 똑같이 걸린다.

불변식:
  R1 한 번도 주문이 접수되지 않은 자식(FAILED/STOPPED · 단계 0 · 수량·평단 없음)만 다시 넣는다.
  R2 주 계정 전략이 1단계 보유 중(STAGE1_OPEN · 수량 있음)일 때만 — 끝났거나 일부 익절·추가 진입한 뒤엔 안 넣는다.
  R3 서브계정 거래소에 같은 종목·방향 포지션이나 그 종목 미체결 주문이 있으면 안 넣는다. 조회 실패 = 안 넣음(fail-closed).
     첫 시도 뒤 접수·체결된 진입 주문 기록이 있어도 안 넣는다 — 응답만 끊기고 실제로는 체결됐던 주문의 중복을 막는다.
     남의 주문일 수 있으므로 여기서 취소하지 않는다(사람이 정리).
  R4 동시에 두 번 눌러도 주문은 한 번 — 상태를 조건부 UPDATE 로 먼저 차지한 요청만 주문한다.
  R5 자본 = 주 계정 자본 × 지금 비율 = 사람이 확인창에서 본 금액(다르면 안 넣음). 복제 스위치·계정 켜짐·비율 상한·Kill-Switch 는 처음 복제와 같은 판정(current_targets).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from app.services import copy_orders as CO

logger = logging.getLogger(__name__)

RETRYABLE = ("FAILED", "STOPPED")
COOLDOWN_SECONDS = 60   # 실패 직후 다시 누르기 막음(시간 초과 주문이 거래소에 늦게 보일 수 있음) — Claude가 정함


class CopyRetryRefused(ValueError):
    """조건이 안 맞아 주문을 내지 않음 — 문구를 그대로 사람에게 보여 준다."""


class CopyRetryFailed(RuntimeError):
    """주문을 시도했지만 실패 — 자식은 다시 FAILED."""


def _s(d: Decimal | None) -> str | None:
    return None if d is None else format(d.normalize(), "f")


def _utc(d: datetime | None) -> datetime | None:
    return d.replace(tzinfo=timezone.utc) if d is not None and d.tzinfo is None else d


def _why(e: BaseException) -> str:
    """사람에게 보일 사유. 우리가 직접 쓴 문구로 확인된 것만 그대로, 나머지는 종류 + 거래소 오류 번호만(원문에 주소·서명이 섞일 수 있음)."""
    from app.services.auto_trading_halt import is_halt_error
    from app.services.execution_service import PreflightCheckFailed
    if isinstance(e, PreflightCheckFailed) or (isinstance(e, ValueError) and is_halt_error(e)):
        return str(e)[:300]
    if isinstance(e, ValueError) and str(e).startswith("Account kill-switch"):
        return "이 계정의 Kill-Switch 가 켜져 있습니다."
    return CO._safe_reason(e)


def _check_parent(db: Any, c: Any, user_id: int):
    """R2 — 주 계정 전략이 처음 진입한 그대로 보유 중인가."""
    from app.models.strategy_instance import StrategyInstance as SI
    from app.services import auto_trading_halt as _h
    from app.services.primary_account import primary_account_id
    p = db.get(SI, c.copy_parent_id, populate_existing=True)
    if p is None or p.user_id != user_id or (_h.is_manual_strategy(p) and not CO.is_legacy_manual(p)) or primary_account_id(db) != int(p.exchange_account_id):
        raise CopyRetryRefused("따라 할 주 계정 전략을 찾을 수 없습니다.")
    if p.is_archived or p.status != "STAGE1_OPEN" or int(p.current_stage or 0) != 1 or not (p.current_position_qty or 0):
        raise CopyRetryRefused(f"주 계정 #{p.id} 이(가) 처음 진입한 그대로 보유 중일 때만 넣을 수 있습니다 (현재 {p.status}).")
    return p


def _check_db(db: Any, child_id: int, user_id: int, now: datetime):
    """DB 만 보는 조건(R1·R2·R5). 통과하면 (child, parent, target, capital)."""
    from app.models.strategy_instance import StrategyInstance as SI
    from app.services.copy_accounts import copy_capital
    c = db.get(SI, child_id)
    if c is None or c.user_id != user_id:
        raise CopyRetryRefused("전략을 찾을 수 없습니다.")
    if not CO.is_copy(c):
        raise CopyRetryRefused("서브계정 따라 하기로 만든 전략이 아닙니다.")
    if (c.status not in RETRYABLE or c.is_archived or int(c.current_stage or 0) != 0
            or (c.current_position_qty or 0) or (c.avg_entry_price or 0)):
        raise CopyRetryRefused(f"주문이 거절된 건만 다시 넣을 수 있습니다 (현재 상태 {c.status}).")
    upd = _utc(c.updated_at)
    if upd is not None and upd > now - timedelta(seconds=COOLDOWN_SECONDS):
        raise CopyRetryRefused(f"방금 처리한 건입니다. {COOLDOWN_SECONDS}초 뒤에 다시 눌러 주세요.")
    p = _check_parent(db, c, user_id)
    if not CO.mode_on(db):
        raise CopyRetryRefused("「따라 하기」 전체 스위치가 꺼져 있습니다.")
    t = next((x for x in CO.current_targets(db) if x.account_id == int(c.exchange_account_id)), None)
    if t is None:
        raise CopyRetryRefused(f"계정 #{c.exchange_account_id} 이(가) 따라 하기 대상이 아닙니다 (꺼짐·비율·Kill-Switch 확인).")
    cap = copy_capital(p.total_capital, t.ratio)
    if cap is None:
        raise CopyRetryRefused("따라 할 금액을 계산하지 못했습니다 (비율·자본 확인).")
    return c, p, t, cap


def _check_exchange(svc: Any, c: Any, now: datetime) -> Decimal:
    """거래소 조건(R3). 통과하면 현재가(mark)."""
    since = _utc(c.created_at) - timedelta(minutes=1)
    if since < now - timedelta(days=7) + timedelta(minutes=5):   # 거래소 주문 기록 조회 한도 7일 — 첫 시도까지 못 보면 넣지 않는다
        raise CopyRetryRefused("7일이 지난 건은 첫 주문 기록을 확인할 수 없어 다시 넣지 않습니다.")
    try:
        pos = svc.client.get_position_risk(symbol=c.symbol)
        orders = svc.client.list_open_orders(symbol=c.symbol)
        entry_side = "SELL" if c.side == "SHORT" else "BUY"
        history = svc.client.list_all_orders(symbol=c.symbol, start_time=int(since.timestamp() * 1000))
        if len(history) >= 1000:
            raise RuntimeError("history truncated")   # 잘린 기록으로는 판정하지 않는다
        past = [o for o in history if o.get("side") == entry_side and o.get("positionSide") in (c.side, "BOTH")
                and (Decimal(str(o.get("executedQty") or 0)) != 0 or o.get("status") in ("NEW", "PARTIALLY_FILLED", "FILLED"))]
        pos = [pos] if isinstance(pos, dict) else list(pos)
        mine = [x for x in pos if x.get("symbol") == c.symbol]
        held = [x for x in mine if x.get("positionSide") in (c.side, "BOTH") and Decimal(str(x.get("positionAmt") or 0)) != 0]
        mark = next((Decimal(str(x["markPrice"])) for x in mine if Decimal(str(x.get("markPrice") or 0)) > 0), None)
        n_orders = len(orders)
    except Exception as e:  # noqa: BLE001 — 모르면 넣지 않는다
        raise CopyRetryRefused(f"거래소 조회 실패 — 주문하지 않았습니다 ({CO._safe_reason(e)}).") from e
    if held:
        raise CopyRetryRefused(f"계정 #{c.exchange_account_id} 에 이미 {c.symbol} {c.side} 포지션이 있습니다. 바이낸스 앱에서 확인해 주세요.")
    if n_orders:
        raise CopyRetryRefused(f"계정 #{c.exchange_account_id} 에 {c.symbol} 미체결 주문이 {n_orders}건 있습니다. 먼저 취소한 뒤 다시 눌러 주세요.")
    if past:
        raise CopyRetryRefused(f"계정 #{c.exchange_account_id} 에 첫 시도 뒤 접수된 {c.symbol} {c.side} 진입 주문 기록이 {len(past)}건 있습니다. "
                               "중복 주문을 막기 위해 넣지 않았습니다. 바이낸스 앱에서 확인해 주세요.")
    if mark is None:
        raise CopyRetryRefused("현재가를 읽지 못해 주문하지 않았습니다.")
    return mark


def _service(db: Any, c: Any, make_service):
    keys = CO._keys_for(db, int(c.exchange_account_id))
    if make_service is not None:
        return make_service(keys)
    from app.services.execution_service import ExecutionService
    return ExecutionService(db, **keys)


def check(db: Any, child_id: int, *, user_id: int, make_service=None, now: datetime | None = None) -> dict:
    """누르기 전 확인 화면용 — 주문·쓰기 없음. 안 되면 CopyRetryRefused."""
    now = now or datetime.now(timezone.utc)
    c, p, t, cap = _check_db(db, child_id, user_id, now)
    mark = _check_exchange(_service(db, c, make_service), c, now)
    lev = Decimal(str(c.leverage or 1))
    pavg = Decimal(str(p.avg_entry_price or 0))
    gap = None
    if pavg > 0:   # + = 주 계정보다 불리한 가격
        gap = (pavg - mark if c.side == "SHORT" else mark - pavg) / pavg * 100
    return {"child_id": c.id, "parent_id": p.id, "account_id": c.exchange_account_id, "symbol": c.symbol, "side": c.side,
            "capital": str(cap), "leverage": int(lev), "mark_price": _s(mark),
            "est_qty": _s(CO._floor_step(cap * lev / mark, CO._step_size(db, c.symbol))),
            "parent_avg_price": _s(pavg) if pavg > 0 else None,
            "worse_pct": str(gap.quantize(Decimal("0.01"))) if gap is not None else None}


def retry(db: Any, child_id: int, *, user_id: int, expected_capital: Any, make_service=None, now: datetime | None = None) -> dict:
    """확인을 처음부터 다시 하고 시장가로 한 번 주문한다. 안 되면 CopyRetryRefused(주문 안 냄) / CopyRetryFailed(시도 실패)."""
    from sqlalchemy import update
    from app.models.risk_event import RiskEvent
    from app.models.strategy_instance import StrategyInstance as SI
    now = now or datetime.now(timezone.utc)
    c, p, t, cap = _check_db(db, child_id, user_id, now)
    if cap != Decimal(str(expected_capital)):
        raise CopyRetryRefused(f"확인하신 금액({expected_capital} USDT)과 지금 계산한 금액({cap} USDT)이 다릅니다. 다시 눌러 확인해 주세요.")
    svc = _service(db, c, make_service)
    _check_exchange(svc, c, now)
    # R4: 먼저 차지한 요청만 진행 (updated_at 도 다시 봐야 — 그 사이 다른 요청이 실패로 되돌린 행도 거른다)
    got = db.execute(update(SI).where(SI.id == c.id, SI.status == c.status, SI.current_stage == 0,
                                   SI.updated_at <= now - timedelta(seconds=COOLDOWN_SECONDS))
                     .values(status="WAITING", last_error_message=None, stopped_at=None, updated_at=datetime.now(timezone.utc))
                     .execution_options(synchronize_session=False))
    db.commit()
    if got.rowcount != 1:
        raise CopyRetryRefused("이미 처리 중입니다. 잠시 뒤 화면을 새로 고쳐 주세요.")
    try:
        db.refresh(c)
        CO.scale_plans(c, p, ratio=t.ratio, step_size=CO._step_size(db, c.symbol))
        c.total_capital = cap
        db.add(RiskEvent(strategy_instance_id=c.id, event_type="COPY_RETRY", severity="INFO",
                         title="👥 서브계정 다시 따라 넣기",
                         message=f"사람이 누름 — 부모 #{p.id} {c.symbol} {c.side} → 계정 #{c.exchange_account_id} 자본 {cap}",
                         event_payload={"parent_id": p.id, "account_id": c.exchange_account_id, "child_id": c.id}))
        db.commit()
        _check_parent(db, c, user_id)   # 확인하는 사이 주 계정이 끝났으면 주문하지 않는다(주문 직전 다시 읽음)
        svc.start_stage1(c.id, origin=CO.COPY_ORIGIN, force_market=True)
    except CopyRetryRefused:            # 주문 전에 멈춤 — 상태만 되돌린다
        db.rollback()
        c.status = "FAILED"
        c.last_error_message = "복제 실패: 주문 직전 주 계정 상태가 바뀜(주문 안 냄)"
        db.commit()
        raise
    except Exception as e:  # noqa: BLE001
        logger.warning("[Fix541] 다시 따라 넣기 실패 child=#%s: %s", child_id, type(e).__name__)
        why = _why(e)
        CO._fail(db, p, int(t.account_id), child_id, e)
        raise CopyRetryFailed(why) from e
    logger.info("[Fix541] 다시 따라 넣기 parent=#%s → 계정 #%s child=#%s 자본 %s", p.id, t.account_id, child_id, cap)
    return {"child_id": child_id, "parent_id": p.id, "account_id": t.account_id, "capital": str(cap)}
