"""👥 다계정 3b (2026-12-09 사장님 「배포 끝나면 3b 진행해줘」 · D-180 A안) — 주 계정 자동 진입을 서브계정에 복제한다.

흐름: ExecutionService.start_stage1(부모) 가 1차 주문을 낸 뒤 spawn_copies() 를 부른다.
  대상 계정(copy_accounts.copy_targets)마다 ① 복제 자식 전략 행을 만들고 ② 그 계정 키로 만든 ExecutionService 로
  start_stage1(자식, origin="copy") 을 부른다. 그다음부터 자식은 자기 단계·TP/SL·reconcile·청산 엔진(전략 행의 계정 키)으로만 관리된다.

규칙 (이 모듈이 유일한 진실):
  · 전역 스위치 system_settings `copy_orders_mode` = "on" 일 때만. 기본·없음·읽기 실패·모르는 값 = off(복제 없음).
  · 부모 조건: 자동 진입(수동 버튼 아님) · 사람이 만든 전략 아님 · 자식이 아님 · 부모 계정 = 주 계정.
    예외(Fix 572 · 2026-12-20 사장님 「복제도 같이 해서 사용할수 있게 해줘」): 사람이 「새 전략(기존 방식)」을 시작하면서 「서브계정에도 같이 넣기」를 체크한 그 한 번.
  · 자식 자본 = copy_capital(부모 total_capital, 비율) — None 이면 그 계정 건너뜀. 단계 계획의 계획 자본·계획 수량·추가 증거금도 같은 비율.
  · 계정마다 독립 — 한 계정 실패(행 생성·키·주문)가 부모·다른 계정을 막지 않는다. 실패는 자식 FAILED + RiskEvent COPY_ORDER_FAILED.
  · 같은 부모·같은 계정 자식은 하나뿐(DB 유일 색인 uq_strategy_copy_parent_account) — 이미 있으면 건너뜀.
  · 계획 수량은 심볼 수량 단위(step_size)로 내림 — 비율을 곱한 값(예 13135 × 0.5 = 6567.5)을 그대로 내면 거래소가 -1111 로 거절한다(Fix 540).
  · 부모 1차가 시장가였으면 자식도 시장가(Fix 540) — 지정가로 내면 부모만 들어가고 자식은 안 체결될 수 있다.
  · 실패는 텔레그램 한 통으로도 알린다(Fix 540). 키 원문은 로그·이벤트에 남기지 않는다.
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


def _floor_step(v: Any, step: Any) -> Decimal | None:
    """수량을 거래소 수량 단위로 내림. 단위를 모르면 0.001 (ExecutionService._floor_qty_to_step 과 같은 기본값)."""
    if v is None:
        return None
    try:
        s = Decimal(str(step)) if step is not None else Decimal("0")
    except Exception:  # noqa: BLE001
        s = Decimal("0")
    if not s.is_finite() or s <= 0:
        s = Decimal("0.001")
    return (Decimal(str(v)) // s) * s


def _step_size(db: Any, symbol: str) -> Any:
    from sqlalchemy import select
    from app.models.symbol import Symbol
    return db.execute(select(Symbol.step_size).where(Symbol.symbol == symbol)).scalars().first()


def build_child(parent: Any, *, account_id: int, ratio: Decimal, capital: Decimal, step_size: Any = None):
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
        _scale_plan(sp, p, ratio, step_size)
        child.stage_plans.append(sp)
    return child


def _scale_plan(sp: Any, p: Any, ratio: Decimal, step_size: Any) -> None:
    # 금액 칸은 0.01 내림 — 각 내림의 합 ≤ 합의 내림 = copy_capital 과 같은 규칙 → Σ 계획 자본 ≤ 자식 총자본(부모 계획 합 ≤ 부모 자본일 때)
    sp.planned_capital = _scale(p.planned_capital, ratio, "0.01") or Decimal("0")
    sp.planned_qty = _floor_step(_scale(p.planned_qty, ratio, "0.00000001"), step_size)   # Fix 540
    sp.additional_margin_usdt = _scale(p.additional_margin_usdt, ratio, "0.01")


def scale_plans(child: Any, parent: Any, *, ratio: Decimal, step_size: Any) -> None:
    """이미 있는 자식의 단계 계획을 지금 비율로 다시 맞춘다(Fix 541). 부모에 없는 단계가 있으면 ValueError."""
    src = {p.stage_no: p for p in parent.stage_plans or []}
    for sp in child.stage_plans or []:
        if sp.stage_no not in src:
            raise ValueError(f"주 계정에 없는 단계 {sp.stage_no}")
        _scale_plan(sp, src[sp.stage_no], ratio, step_size)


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


def is_legacy_manual(parent: Any) -> bool:
    """사람이 「➕ 새 전략 (기존 방식)」 창으로 만든 전략인가 (OBV 자동·워커가 만든 것은 아니다)."""
    from app.core.risk_constants import LEGACY_MANUAL_PROFILE
    from app.services import auto_trading_halt as _h
    return _h.is_manual_strategy(parent) and str(getattr(parent, "entry_profile", None) or "") == LEGACY_MANUAL_PROFILE


def eligible_parent(db: Any, parent: Any, origin: str, *, manual_opt_in: bool = False) -> bool:
    if parent is None or is_copy(parent) or origin == COPY_ORIGIN:
        return False
    if str(getattr(parent, "entry_origin", None) or "") == "auto_npl":   # 🪜 Fix 599 사다리는 단계 추가·익절가 갱신이 복제되지 않는다 → 주 계정만
        return False
    from app.services import auto_trading_halt as _h
    if _h.is_manual_action(origin) or _h.is_manual_strategy(parent):   # 사람이 누른 진입·사람이 만든 전략은 복제 안 함
        # Fix 572: 단, 기존 방식 전략을 사람이 시작하면서 체크한 경우만(True 그 자체 — 1·"true" 는 아님)
        if not (manual_opt_in is True and _h.is_manual_action(origin) and is_legacy_manual(parent)):
            return False
    if not mode_on(db):
        return False
    try:
        from app.services.primary_account import primary_account_id
        return primary_account_id(db) == int(parent.exchange_account_id)
    except Exception:  # noqa: BLE001
        return False


def manual_copy_block(db: Any, parent: Any) -> str | None:
    """Fix 572 — 체크하고 시작할 때 **주 계정 주문 전에** 본다. 복제할 수 없는 이유(사람용 문구) · 되면 None."""
    if not mode_on(db):
        return "「따라 하기」 전체 스위치가 꺼져 있습니다."
    if is_copy(parent) or not is_legacy_manual(parent):
        return "서브계정에 같이 넣기는 「새 전략 (기존 방식)」에서만 됩니다."
    if not eligible_parent(db, parent, "manual", manual_opt_in=True):
        return "주 계정 전략만 서브계정에 같이 넣을 수 있습니다."
    if not current_targets(db):
        return "지금 따라 할 서브계정이 없습니다 (계정 켜짐·비율·Kill-Switch 확인)."
    return None


def has_copies(db: Any, parent: Any) -> bool:
    from sqlalchemy import select
    from app.models.strategy_instance import StrategyInstance
    return db.execute(select(StrategyInstance.id).where(StrategyInstance.copy_parent_id == parent.id).limit(1)).scalar() is not None


def followed_parent(db: Any, parent: Any) -> bool:
    """대조(Fix 542) 대상 = 자동 복제 부모, 또는 사람이 체크해서 실제로 복제 행이 생긴 기존 방식 전략."""
    return eligible_parent(db, parent, "auto") or (eligible_parent(db, parent, "manual", manual_opt_in=True) and has_copies(db, parent))


def result_text(results: list[dict]) -> str:
    """시작 응답에 붙일 계정별 결과 한 줄."""
    if not results:
        return "서브계정: 들어간 계정 없음 — 확인 필요"
    groups = {"ok": [], "already": [], "bad": []}
    for r in results:
        groups["ok" if r.get("ok") else "already" if r.get("why") == "already" else "bad"].append(f"#{r['account_id']}")
    parts = ((groups["ok"], "곳 주문함", ""), (groups["already"], "곳 이미 있음", ""), (groups["bad"], "곳 실패", " — 바이낸스 앱 확인"))
    return "서브계정: " + " · ".join(f"{len(g)}{t} ({', '.join(g)}){tail}" for g, t, tail in parts if g)


def current_targets(db: Any) -> list:
    """지금 복제 대상 계정·비율 — 처음 복제와 다시 따라 넣기(Fix 541)가 같은 판정을 쓴다."""
    from sqlalchemy import select
    from app.models.exchange_account import ExchangeAccount
    from app.services.account_kill_switch_service import AccountKillSwitchService
    from app.services.copy_accounts import copy_targets, ratio_max
    from app.services.primary_account import primary_account
    accounts = db.execute(select(ExchangeAccount).order_by(ExchangeAccount.id.asc())).scalars().all()
    ks = AccountKillSwitchService(db)
    return copy_targets(primary_account(db), accounts, max_ratio=ratio_max(db),
                        kill_switch_on=lambda aid: bool(ks.is_enabled(aid)))


def _safe_reason(e: BaseException) -> str:
    """외부 전송용 사유 — 예외 원문은 싣지 않는다(요청 본문·키가 섞일 수 있음). 종류 + 거래소 오류 번호만. 원문은 DB 이벤트에."""
    from app.integrations.binance.client import BinanceAPIError
    code = e.code if isinstance(e, BinanceAPIError) and isinstance(e.code, int) else None
    return type(e).__name__ + (f" (거래소 오류 번호 {code})" if code is not None else "")


def _alert_failures(db: Any, parent: Any, fails: list[tuple[int, int | None, str]]) -> None:
    """실패한 계정들을 텔레그램 한 통으로 — 모든 계정 주문을 시도한 뒤에만 부른다(전송이 느려도 주문을 늦추지 않게)."""
    if not fails:
        return
    try:
        from app.services.notification_service import NotificationService
        lines = [f"계정 #{a}" + (f" (전략 #{c})" if c else "") + f": {why}" for a, c, why in fails]
        NotificationService(db).send_system_alert(
            title=f"👥 서브계정 따라 하기 실패 — 주 계정 #{parent.id} {parent.symbol} {parent.side}",
            body="주 계정은 진입했지만 아래 서브계정은 주문이 실패했습니다.\n" + "\n".join(lines)
                 + "\n바이낸스 앱에서 그 계정 포지션이 없는지 확인해 주세요. 자동으로 다시 넣지 않습니다."
                 + (" 전략 번호가 있는 건은 전략 목록의 「👥 다시 따라 넣기」로 넣을 수 있습니다." if any(c for _a, c, _w in fails) else ""))
    except Exception as e:  # noqa: BLE001
        logger.warning("[3b] 복제 실패 알림 실패 parent=%s: %s", getattr(parent, "id", "?"), type(e).__name__)


def spawn_copies(db: Any, parent: Any, *, origin: str, make_service=None, force_market: bool = False, manual_opt_in: bool = False) -> list[dict]:
    """부모 1차 주문 뒤 부른다. 반환 = 계정별 결과 [{account_id, child_id, ok, why}]. 예외를 밖으로 던지지 않는다."""
    out: list[dict] = []
    try:
        if not eligible_parent(db, parent, origin, manual_opt_in=manual_opt_in):
            return out
        from sqlalchemy import select
        from app.models.strategy_instance import StrategyInstance
        from app.services.copy_accounts import copy_capital
        targets = current_targets(db)
    except Exception as e:  # noqa: BLE001
        logger.warning("[3b] 복제 대상 판정 실패 parent=%s: %s", getattr(parent, "id", "?"), type(e).__name__)
        return out
    if make_service is None:
        from app.services.execution_service import ExecutionService

        def make_service(keys: dict):
            return ExecutionService(db, **keys)
    fails: list[tuple[int, int | None, str]] = []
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
                fails.append((t.account_id, None, "따라 할 금액을 계산하지 못함(비율·자본 확인)"))
                continue
            child = build_child(parent, account_id=t.account_id, ratio=t.ratio, capital=cap,
                                step_size=_step_size(db, parent.symbol))
            db.add(child)
            db.commit()
            child_id = child.id
            svc = make_service(_keys_for(db, t.account_id))
            svc.start_stage1(child_id, origin=COPY_ORIGIN, force_market=force_market)
            logger.info("[3b] 복제 진입 parent=#%s → 계정 #%s child=#%s 자본 %s", parent.id, t.account_id, child_id, cap)
            out.append({"account_id": t.account_id, "child_id": child_id, "ok": True, "why": ""})
        except Exception as e:  # noqa: BLE001 — 한 계정 실패가 부모·다른 계정을 막지 않는다
            logger.warning("[3b] 복제 실패 parent=#%s 계정 #%s: %s", parent.id, t.account_id, type(e).__name__)
            _fail(db, parent, t.account_id, child_id, e)
            fails.append((t.account_id, child_id, _safe_reason(e)))
            out.append({"account_id": t.account_id, "child_id": child_id, "ok": False, "why": type(e).__name__})
    _alert_failures(db, parent, fails)
    return out


def row_keys(db: Any, si: Any, default_keys: dict) -> dict:
    """주 계정 키로 기존 전략을 닫는 워커용 — 복제 자식이면 그 계정 키, 아니면 원래 키(옛 동작)."""
    if is_copy(si):
        return _keys_for(db, int(si.exchange_account_id))
    return default_keys


MIRROR_GRACE_SECONDS = 30   # 부모가 끝난 뒤 자식 자기 TP/SL 이 먼저 닫을 여유(초) — Claude가 정함 · 설정 키 copy_mirror_grace_seconds
#   Fix 542: 120 → 30. 손절·익절 엔진은 15초마다 부모·자식을 같이 보므로 두 번이면 충분하다(#4676: 주 종료 뒤 162초에 따라 닫음).
GRACE_KEY = "copy_mirror_grace_seconds"


def grace_seconds(db: Any) -> int:
    """설정 키(10~3600)를 읽고, 없음·읽기 실패·범위 밖 = 기본값."""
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
    부모가 끝난 지 grace_seconds(설정 copy_mirror_grace_seconds, 기본 30) 가 지나야 닫는다(같은 TP/SL 이면 자식 엔진이 먼저 닫는다).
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
    from app.services.copy_solo import is_solo
    for c in rows:
        if is_solo(c):          # 👥 Fix 594: 주 계정 없이 들어간 자식 — 부모는 처음부터 끝나 있다. 자기 손절·익절로만 닫힌다
            continue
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


STUCK_MINUTES = 10   # 복제 자식이 주문 없이 WAITING 으로 이만큼 남으면 알림 — Claude가 정함 · 설정 copy_stuck_minutes(2~1440)
STUCK_KEY = "copy_stuck_minutes"


def stuck_minutes(db: Any) -> int:
    try:
        from app.models.system_setting import SystemSetting
        row = db.get(SystemSetting, STUCK_KEY)
        v = int(float(row.value)) if row is not None else STUCK_MINUTES
        return v if 2 <= v <= 1440 else STUCK_MINUTES
    except Exception:  # noqa: BLE001
        return STUCK_MINUTES


def stuck_children_once(db: Any, *, now=None) -> dict:
    """Fix 538 — 자식 행을 만든 뒤 주문 전에 프로세스가 멈춘 경우(3b 한계)를 사람이 알게 한다. **알림만** — 상태·주문은 안 건드린다.

    WAITING · 단계 0 · 수량 없음 · 만든 지 stuck_minutes 넘음 → RiskEvent COPY_CHILD_STUCK(자식당 한 번) + 텔레그램.
    주문이 실제로 나갔는지는 거래소에서 사람이 확인(나갔다면 reconcile 이 붙임). 키·잔액 조회 없음.
    """
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import select
    from app.models.risk_event import RiskEvent
    from app.models.strategy_instance import StrategyInstance as SI
    out = {"stuck": 0, "alerted": 0}
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=stuck_minutes(db))
    rows = db.execute(select(SI).where(SI.copy_parent_id.is_not(None), SI.status == "WAITING", SI.is_archived.is_(False),
                                       SI.created_at <= cutoff, SI.updated_at <= cutoff)).scalars().all()   # updated_at: 방금 다시 넣는 중(Fix 541)인 행 제외
    for c in rows:
        if int(c.current_stage or 0) != 0 or (c.current_position_qty or 0):
            continue
        out["stuck"] += 1
        seen = db.execute(select(RiskEvent.id).where(RiskEvent.strategy_instance_id == c.id,
                                                     RiskEvent.event_type == "COPY_CHILD_STUCK").limit(1)).scalar()
        if seen is not None:
            continue
        msg = (f"복제 #{c.id} (부모 #{c.copy_parent_id} → 계정 #{c.exchange_account_id}) {c.symbol} {c.side} 가 "
               f"주문 없이 대기 중 — 거래소에 포지션이 있는지 확인 필요(없으면 이 행을 멈춤 처리)")
        # 알림 먼저 → 보낸 경우에만 기록(Codex: 기록 뒤 전송 실패면 영구 누락). 전송 실패면 다음 분에 다시.
        # 제목에 자식 번호 — send() 의 60초 같은 제목 중복 차단이 다른 자식 알림을 삼키지 않게.
        title = f"👥 서브계정 복제 대기 멈춤 #{c.id}"
        try:
            from app.services.notification_service import NotificationService
            n = NotificationService(db).send_system_alert(title=title, body=msg)
            ok = getattr(n, "send_status", None) == "SENT"
        except Exception as e:  # noqa: BLE001
            logger.warning("[3b] 멈춘 복제 알림 실패 #%s: %s", c.id, type(e).__name__)
            db.rollback()
            ok = False
        if not ok:
            continue
        try:
            db.add(RiskEvent(strategy_instance_id=c.id, event_type="COPY_CHILD_STUCK", severity="WARN",
                             title=title, message=msg,
                             event_payload={"child_id": c.id, "parent_id": c.copy_parent_id, "account_id": c.exchange_account_id}))
            db.commit()
            out["alerted"] += 1
        except Exception as e:  # noqa: BLE001 — 기록 실패면 다음 분에 한 번 더 알릴 수 있다(누락보다 낫다)
            logger.warning("[3b] 멈춘 복제 기록 실패 #%s: %s", c.id, type(e).__name__)
            db.rollback()
    return out


def run_mirror_close_once() -> dict:
    from app.core.database import SessionLocal
    db = SessionLocal()
    try:
        out = mirror_close_once(db)
        try:
            out["stuck"] = stuck_children_once(db)
        except Exception as e:  # noqa: BLE001 — 따라 닫기를 막지 않는다
            logger.warning("[3b] 멈춘 복제 점검 실패: %s", type(e).__name__)
            db.rollback()
        return out
    finally:
        db.close()
