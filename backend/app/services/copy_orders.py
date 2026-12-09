"""👥 다계정 3b (2026-12-09 사장님 「배포 끝나면 3b 진행해줘」 · D-180 A안) — 주 계정 자동 진입을 서브계정에 복제한다.

흐름: ExecutionService.start_stage1(부모) 가 1차 주문을 낸 뒤 spawn_copies() 를 부른다.
  대상 계정(copy_accounts.copy_targets)마다 ① 복제 자식 전략 행을 만들고 ② 그 계정 키로 만든 ExecutionService 로
  start_stage1(자식, origin="copy") 을 부른다. 그다음부터 자식은 자기 단계·TP/SL·reconcile·청산 엔진(전략 행의 계정 키)으로만 관리된다.

규칙 (이 모듈이 유일한 진실):
  · 전역 스위치 system_settings `copy_orders_mode` = "on" 일 때만. 기본·없음·읽기 실패·모르는 값 = off(복제 없음).
  · 부모 조건: 자동 진입(수동 버튼 아님) · 사람이 만든 전략 아님 · 자식이 아님 · 부모 계정 = 주 계정.
  · 자식 자본 = copy_capital(부모 total_capital, 비율) — None 이면 그 계정 건너뜀. 단계 계획의 계획 자본·계획 수량·추가 증거금도 같은 비율.
  · 계정마다 독립 — 한 계정 실패(행 생성·키·주문)가 부모·다른 계정을 막지 않는다. 실패는 자식 FAILED + RiskEvent COPY_ORDER_FAILED.
  · 같은 부모·같은 계정 자식은 하나뿐(DB 유일 색인 uq_strategy_copy_parent_account) — 이미 있으면 건너뜀.
  · 키 원문은 로그·이벤트에 남기지 않는다.
"""
from __future__ import annotations

import logging
from decimal import ROUND_DOWN, Decimal
from typing import Any

logger = logging.getLogger(__name__)

MODE_KEY = "copy_orders_mode"
COPY_ORIGIN = "copy"

# 복제하지 않는 칸 — 정체(계정·부모·자본)와 실행 상태(수량·평단·손익·시각·오류)는 자식이 새로 시작한다.
_SKIP = frozenset({
    "id", "exchange_account_id", "copy_parent_id", "total_capital",
    "current_stage", "avg_entry_price", "current_position_qty", "invested_capital", "realized_pnl", "unrealized_pnl",
    "liquidation_price", "status", "reentry_ready", "last_error_code", "last_error_message", "started_at", "stopped_at",
    "max_loss_pct", "max_profit_pct", "crisis_mode_triggered_at", "crisis_first_tp_done_at", "peak_pnl_pct_after_first_tp",
    "cumulative_realized_loss", "last_liquidation_price", "resistance_detected_at", "resistance_reversal_triggered_at",
    "is_archived", "archived_at", "created_at", "updated_at",
})
_PLAN_COPY = ("stage_no", "side", "trigger_mode", "trigger_percent", "trigger_price", "is_enabled")


def mode_on(db: Any) -> bool:
    try:
        from app.models.system_setting import SystemSetting
        row = db.get(SystemSetting, MODE_KEY)
        return row is not None and str(row.value or "").strip().lower() == "on"
    except Exception:  # noqa: BLE001 — 읽기 실패 = off
        return False


def is_copy(si: Any) -> bool:
    return getattr(si, "copy_parent_id", None) is not None


def _scale(v: Any, ratio: Decimal, places: str) -> Decimal | None:
    if v is None:
        return None
    try:
        d = Decimal(str(v)) * ratio
    except Exception:  # noqa: BLE001
        return None
    return d.quantize(Decimal(places), rounding=ROUND_DOWN)


def build_child(parent: Any, *, account_id: int, ratio: Decimal, capital: Decimal):
    """부모에서 자식 전략 행(+단계 계획)을 만든다 — DB 에 넣지 않는다(순수)."""
    from app.models.strategy_instance import StrategyInstance
    from app.models.strategy_stage_plan import StrategyStagePlan
    child = StrategyInstance()
    for col in StrategyInstance.__table__.columns:
        if col.name in _SKIP:
            continue
        setattr(child, col.name, getattr(parent, col.name))
    child.exchange_account_id = int(account_id)
    child.copy_parent_id = int(parent.id)
    child.total_capital = capital
    child.status = "WAITING"
    child.current_stage = 0
    for p in sorted(parent.stage_plans or [], key=lambda x: x.stage_no):
        sp = StrategyStagePlan(**{k: getattr(p, k) for k in _PLAN_COPY})
        # 금액 칸은 0.01 내림 — 각 내림의 합 ≤ 합의 내림 = copy_capital 과 같은 규칙 → Σ 계획 자본 ≤ 자식 총자본(부모 계획 합 ≤ 부모 자본일 때)
        sp.planned_capital = _scale(p.planned_capital, ratio, "0.01") or Decimal("0")
        sp.planned_qty = _scale(p.planned_qty, ratio, "0.00000001")
        sp.additional_margin_usdt = _scale(p.additional_margin_usdt, ratio, "0.01")
        child.stage_plans.append(sp)
    return child


def _keys_for(db: Any, account_id: int) -> dict:
    from app.core.crypto import decrypt_text
    from app.models.exchange_account import ExchangeAccount
    acc = db.get(ExchangeAccount, account_id)
    if acc is None:
        raise ValueError(f"계정 #{account_id} 없음")
    return {"api_key": decrypt_text(acc.api_key_enc), "api_secret": decrypt_text(acc.api_secret_enc),
            "is_testnet": bool(acc.is_testnet)}


def _fail(db: Any, parent: Any, account_id: int, child_id: int | None, err: BaseException) -> None:
    from app.models.risk_event import RiskEvent
    try:
        db.rollback()
        if child_id is not None:
            from app.models.strategy_instance import StrategyInstance
            c = db.get(StrategyInstance, child_id)
            # 주문이 나갔을 수 있는 행(단계 ≥1 또는 수량 있음)은 상태를 덮지 않는다 — reconcile·사람이 판단(감사 지적 수용)
            fresh = (c is not None and c.status in ("WAITING", "READY") and int(c.current_stage or 0) == 0
                     and not (c.current_position_qty or 0))
            if fresh:
                c.status = "FAILED"
                c.last_error_message = f"복제 실패: {type(err).__name__} (거래소 포지션 확인 필요)"[:500]
        db.add(RiskEvent(
            strategy_instance_id=child_id or parent.id, event_type="COPY_ORDER_FAILED", severity="WARN",
            title="👥 서브계정 복제 실패",
            message=f"부모 #{parent.id} {parent.symbol} {parent.side} → 계정 #{account_id}: {type(err).__name__} {str(err)[:200]}",
            event_payload={"parent_id": parent.id, "account_id": account_id, "child_id": child_id,
                           "error": type(err).__name__},
        ))
        db.commit()
    except Exception as e:  # noqa: BLE001
        logger.warning("[3b] 복제 실패 기록 실패 parent=%s acc=%s: %s", parent.id, account_id, type(e).__name__)
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass


def eligible_parent(db: Any, parent: Any, origin: str) -> bool:
    if parent is None or is_copy(parent) or origin == COPY_ORIGIN:
        return False
    from app.services import auto_trading_halt as _h
    if _h.is_manual_action(origin) or _h.is_manual_strategy(parent):   # 사람이 누른 진입·사람이 만든 전략은 복제 안 함
        return False
    if not mode_on(db):
        return False
    try:
        from app.services.primary_account import primary_account_id
        return primary_account_id(db) == int(parent.exchange_account_id)
    except Exception:  # noqa: BLE001
        return False


def spawn_copies(db: Any, parent: Any, *, origin: str, make_service=None) -> list[dict]:
    """부모 1차 주문 뒤 부른다. 반환 = 계정별 결과 [{account_id, child_id, ok, why}]. 예외를 밖으로 던지지 않는다."""
    out: list[dict] = []
    try:
        if not eligible_parent(db, parent, origin):
            return out
        from sqlalchemy import select
        from app.models.exchange_account import ExchangeAccount
        from app.models.strategy_instance import StrategyInstance
        from app.services.account_kill_switch_service import AccountKillSwitchService
        from app.services.copy_accounts import copy_capital, copy_targets, ratio_max
        from app.services.primary_account import primary_account
        accounts = db.execute(select(ExchangeAccount).order_by(ExchangeAccount.id.asc())).scalars().all()
        ks = AccountKillSwitchService(db)
        targets = copy_targets(primary_account(db), accounts, max_ratio=ratio_max(db),
                               kill_switch_on=lambda aid: bool(ks.is_enabled(aid)))
    except Exception as e:  # noqa: BLE001
        logger.warning("[3b] 복제 대상 판정 실패 parent=%s: %s", getattr(parent, "id", "?"), type(e).__name__)
        return out
    if make_service is None:
        from app.services.execution_service import ExecutionService

        def make_service(keys: dict):
            return ExecutionService(db, **keys)
    for t in targets:
        child_id = None
        try:
            exists = db.execute(select(StrategyInstance.id).where(
                StrategyInstance.copy_parent_id == parent.id,
                StrategyInstance.exchange_account_id == t.account_id)).scalar()
            if exists is not None:
                out.append({"account_id": t.account_id, "child_id": exists, "ok": False, "why": "already"})
                continue
            cap = copy_capital(parent.total_capital, t.ratio)
            if cap is None:
                out.append({"account_id": t.account_id, "child_id": None, "ok": False, "why": "capital"})
                continue
            child = build_child(parent, account_id=t.account_id, ratio=t.ratio, capital=cap)
            db.add(child)
            db.commit()
            child_id = child.id
            svc = make_service(_keys_for(db, t.account_id))
            svc.start_stage1(child_id, origin=COPY_ORIGIN)
            logger.info("[3b] 복제 진입 parent=#%s → 계정 #%s child=#%s 자본 %s", parent.id, t.account_id, child_id, cap)
            out.append({"account_id": t.account_id, "child_id": child_id, "ok": True, "why": ""})
        except Exception as e:  # noqa: BLE001 — 한 계정 실패가 부모·다른 계정을 막지 않는다
            logger.warning("[3b] 복제 실패 parent=#%s 계정 #%s: %s", parent.id, t.account_id, type(e).__name__)
            _fail(db, parent, t.account_id, child_id, e)
            out.append({"account_id": t.account_id, "child_id": child_id, "ok": False, "why": type(e).__name__})
    return out


def row_keys(db: Any, si: Any, default_keys: dict) -> dict:
    """주 계정 키로 기존 전략을 닫는 워커용 — 복제 자식이면 그 계정 키, 아니면 원래 키(옛 동작)."""
    if is_copy(si):
        return _keys_for(db, int(si.exchange_account_id))
    return default_keys


MIRROR_GRACE_SECONDS = 120   # 부모가 끝난 뒤 자식 자기 TP/SL 이 먼저 닫을 여유(초) — Claude가 정함 · 설정 키 copy_mirror_grace_seconds
GRACE_KEY = "copy_mirror_grace_seconds"


def grace_seconds(db: Any) -> int:
    """설정 키(10~3600)를 읽고, 없음·읽기 실패·범위 밖 = 기본 120."""
    try:
        from app.models.system_setting import SystemSetting
        row = db.get(SystemSetting, GRACE_KEY)
        v = int(float(row.value)) if row is not None else MIRROR_GRACE_SECONDS
        return v if 10 <= v <= 3600 else MIRROR_GRACE_SECONDS
    except Exception:  # noqa: BLE001
        return MIRROR_GRACE_SECONDS


def mirror_close_once(db: Any, *, now=None, make_service=None) -> dict:
    """부모가 끝났는데(TERMINAL) 아직 열린 복제 자식을 그 계정 키로 전량 닫는다.

    왜: 시간 만료·방향 전환·일목 기준선처럼 워커가 부모만 닫는 청산은 자식에게 전해지지 않는다. 자식이 부모보다 오래 남지 않게 한다.
    부모가 끝난 지 grace_seconds(설정 copy_mirror_grace_seconds, 기본 120) 가 지나야 닫는다(같은 TP/SL 이면 자식 엔진이 먼저 닫는다).
    복제를 끈 뒤에도 남은 자식은 계속 따라 닫는다(스위치와 무관). 한 자식 실패는 다음 자식을 막지 않는다.
    """
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import func, select
    from sqlalchemy.orm import aliased
    from app.core.strategy_status import ACTIVE_LIKE, TERMINAL_STATUSES
    from app.models.strategy_instance import StrategyInstance as SI
    out = {"checked": 0, "closed": 0, "failed": 0}
    now = now or datetime.now(timezone.utc)
    from sqlalchemy import and_, or_
    P = aliased(SI)
    parent_end = func.coalesce(P.stopped_at, P.updated_at)
    rows = db.execute(
        select(SI).outerjoin(P, P.id == SI.copy_parent_id)
        .where(SI.copy_parent_id.is_not(None), SI.status.in_(tuple(ACTIVE_LIKE)), SI.is_archived.is_(False),
               or_(P.id.is_(None),   # 부모 행이 지워짐 = 끝난 것으로 봄
                   and_(P.status.in_(tuple(TERMINAL_STATUSES)),
                        parent_end <= now - timedelta(seconds=grace_seconds(db)))))
    ).scalars().all()
    if make_service is None:
        from app.services.execution_service import ExecutionService

        def make_service(keys: dict):
            return ExecutionService(db, **keys)
    for c in rows:
        out["checked"] += 1
        try:
            svc = make_service(_keys_for(db, int(c.exchange_account_id)))
            try:
                svc.client.cancel_all_orders(symbol=c.symbol)
            except Exception:  # noqa: BLE001 — 미체결 취소 실패는 청산을 막지 않는다
                pass
            svc.emergency_close_position(c.id, quantity=Decimal("0"), purpose="copy_mirror")
            out["closed"] += 1
            logger.warning("[3b] 부모 #%s 종료 → 복제 자식 #%s(계정 #%s) 따라 닫음", c.copy_parent_id, c.id, c.exchange_account_id)
        except ValueError as ve:   # 포지션이 이미 없음 = 함수가 정리(STOPPED)하고 알림 — 정상
            out["closed"] += 1
            logger.info("[3b] 자식 #%s 이미 포지션 없음: %s", c.id, str(ve)[:120])
        except Exception as e:  # noqa: BLE001
            out["failed"] += 1
            logger.warning("[3b] 자식 #%s 따라 닫기 실패: %s", c.id, type(e).__name__)
            try:
                db.rollback()
            except Exception:  # noqa: BLE001
                pass
    return out


def run_mirror_close_once() -> dict:
    from app.core.database import SessionLocal
    db = SessionLocal()
    try:
        return mirror_close_once(db)
    finally:
        db.close()
