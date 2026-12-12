"""👥 Fix 541 — 거절된 서브계정 복제 「다시 따라 넣기」. 불변식 R1~R5 는 app/services/copy_retry.py 머리말."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import select, update

import app.core.crypto as crypto
from app.models.risk_event import RiskEvent
from app.models.strategy_instance import StrategyInstance as SI
from app.models.strategy_stage_plan import StrategyStagePlan
from app.models.symbol import Symbol
from app.models.system_setting import SystemSetting
from app.services import copy_orders as CO
from app.services import copy_retry as CR

FLAT = [{"symbol": "CPYUSDT", "positionSide": "SHORT", "positionAmt": "0", "markPrice": "0.15"}]


@pytest.fixture(autouse=True)
def _fake_decrypt(monkeypatch):
    monkeypatch.setattr(crypto, "decrypt_text", lambda v: v.split(":", 1)[1] if isinstance(v, str) and ":" in v else v)


class World:
    """가짜 거래소 + ExecutionService."""
    def __init__(self, db, u, main, sub, parent, child):
        self.db, self.u, self.main, self.sub, self.parent, self.child = db, u, main, sub, parent, child
        self.pos, self.orders, self.history, self.error, self.placed, self.before = FLAT, [], [], None, [], None

    def service(self, keys):
        w = self

        class _C:
            def get_position_risk(self, symbol=None):
                if isinstance(w.pos, Exception):
                    raise w.pos
                return w.pos

            def list_open_orders(self, symbol=None):
                if isinstance(w.orders, Exception):
                    raise w.orders
                return w.orders

            def list_all_orders(self, *, symbol, start_time):
                if isinstance(w.history, Exception):
                    raise w.history
                assert datetime.now(timezone.utc).timestamp() * 1000 - start_time < 7 * 86_400_000 + 120_000
                return w.history

        class _S:
            client = _C()

            def start_stage1(self, sid, origin, force_market=False):
                w.placed.append((keys["api_key"], sid, origin, force_market))
                if w.error:
                    raise w.error
        if self.before:
            self.before()
        return _S()

    def retry(self, **k):
        return CR.retry(self.db, self.child.id, user_id=k.pop("user_id", self.u.id), expected_capital=k.pop("expected_capital", "500"), make_service=self.service, **k)


@pytest.fixture
def w(db_session, make_user, make_exchange_account, make_strategy):
    db, u = db_session, make_user()
    main = make_exchange_account(user=u, api_key_enc="enc:MAIN", is_testnet=False)
    sub = make_exchange_account(user=u, api_key_enc="enc:SUB0", is_testnet=False, copy_enabled=True, copy_capital_ratio=Decimal("0.5"))
    parent = make_strategy(user=u, exchange_account=main, symbol_str="CPYUSDT", side="SHORT", status="STAGE1_OPEN",
                           total_capital=Decimal("1000"), entry_origin="auto_pumpflip")
    parent.leverage, parent.current_stage = 2, 1
    parent.current_position_qty, parent.avg_entry_price = Decimal("-13135"), Decimal("0.1524")
    db.add(StrategyStagePlan(strategy_instance_id=parent.id, stage_no=1, side="SHORT", trigger_mode="IMMEDIATE",
                             planned_capital=Decimal("1000"), planned_qty=Decimal("13135"), trigger_price=Decimal("0.15191")))
    db.add(SystemSetting(key=CO.MODE_KEY, value="on"))
    db.execute(select(Symbol).where(Symbol.symbol == "CPYUSDT")).scalars().first().step_size = Decimal("1")
    db.commit()
    db.refresh(parent)
    child = CO.build_child(parent, account_id=sub.id, ratio=Decimal("0.5"), capital=Decimal("500"))   # 옛 방식 수량 6567.5
    child.status, child.last_error_message = "FAILED", "복제 실패"
    child.created_at = child.updated_at = datetime.now(timezone.utc) - timedelta(hours=3)
    db.add(child)
    db.commit()
    return World(db, u, main, sub, parent, child)


def test_check_shows_amount_and_gap_without_order(w):
    r = CR.check(w.db, w.child.id, user_id=w.u.id, make_service=w.service)
    assert (r["capital"], r["est_qty"], r["account_id"], r["parent_id"]) == ("500.00", "6666", w.sub.id, w.parent.id)
    assert r["worse_pct"] == "1.57"      # SHORT 인데 더 싸게 들어감 = 불리(+)
    w.db.refresh(w.child)
    assert w.placed == [] and w.child.status == "FAILED"


def test_retry_places_one_market_order_with_sub_key(w):
    r = w.retry()
    assert w.placed == [("SUB0", w.child.id, "copy", True)] and r["capital"] == "500.00"
    w.db.refresh(w.child)
    assert w.child.last_error_message is None and w.child.stage_plans[0].planned_qty == Decimal("6567")
    assert w.db.execute(select(RiskEvent).where(RiskEvent.event_type == "COPY_RETRY")).scalars().one()
    with pytest.raises(CR.CopyRetryRefused):     # 바로 다시 눌러도 주문은 한 번
        w.retry()
    assert len(w.placed) == 1


def test_retry_uses_current_ratio(w):
    w.sub.copy_capital_ratio = Decimal("0.2")
    w.db.commit()
    with pytest.raises(CR.CopyRetryRefused, match="다릅니다"):     # 확인창에서 본 금액과 다르면 주문 안 함
        w.retry(expected_capital="500")
    assert w.placed == []
    assert w.retry(expected_capital="200")["capital"] == "200.00"
    w.db.refresh(w.child)
    assert w.child.total_capital == Decimal("200.00") and w.child.stage_plans[0].planned_capital == Decimal("200.00")


def _set(obj, **kw):
    def f(w):
        o = getattr(w, obj)
        for k, v in kw.items():
            setattr(o, k, v)
    return f


OLD = datetime.now(timezone.utc) - timedelta(hours=1)
BLOCK = {
    "child_waiting": _set("child", status="WAITING", updated_at=OLD),
    "child_open": _set("child", status="STAGE1_OPEN", updated_at=OLD),
    "child_stage": _set("child", current_stage=1, updated_at=OLD),
    "child_qty": _set("child", current_position_qty=Decimal("-1"), updated_at=OLD),
    "child_filled_before": _set("child", status="STOPPED", avg_entry_price=Decimal("0.1"), updated_at=OLD),
    "child_archived": _set("child", is_archived=True, updated_at=OLD),
    "just_failed": _set("child", updated_at=datetime.now(timezone.utc) + timedelta(hours=1)),
    "not_copy": _set("child", copy_parent_id=None, updated_at=OLD),
    "parent_done": _set("parent", status="COMPLETED"),
    "parent_tp1": _set("parent", status="TP1_DONE_PARTIAL"),
    "parent_stage2": _set("parent", current_stage=2),
    "parent_no_qty": _set("parent", current_position_qty=Decimal("0")),
    "parent_manual": _set("parent", entry_origin="manual_modal"),
    "copy_disabled": _set("sub", copy_enabled=False),
    "sub_inactive": _set("sub", is_active=False),
    "mode_off": lambda w: setattr(w.db.get(SystemSetting, CO.MODE_KEY), "value", "off"),
    "has_position": lambda w: setattr(w, "pos", [{**FLAT[0], "positionAmt": "-5"}]),
    "one_way_position": lambda w: setattr(w, "pos", [{**FLAT[0], "positionSide": "BOTH", "positionAmt": "5"}]),
    "has_order": lambda w: setattr(w, "orders", [{"orderId": 1}]),
    "pos_error": lambda w: setattr(w, "pos", RuntimeError("x signature=SECRET")),
    "orders_error": lambda w: setattr(w, "orders", RuntimeError("x signature=SECRET")),
    "history_error": lambda w: setattr(w, "history", RuntimeError("x signature=SECRET")),
    "history_filled": lambda w: setattr(w, "history", [{"side": "SELL", "positionSide": "SHORT", "status": "FILLED", "executedQty": "6567"}]),
    "history_new": lambda w: setattr(w, "history", [{"side": "SELL", "positionSide": "SHORT", "status": "NEW", "executedQty": "0"}]),
    "history_partial_cancel": lambda w: setattr(w, "history", [{"side": "SELL", "positionSide": "SHORT", "status": "CANCELED", "executedQty": "3"}]),
    "history_truncated": lambda w: setattr(w, "history", [{"side": "BUY", "positionSide": "SHORT", "status": "FILLED"}] * 1000),
    "older_than_7d": _set("child", created_at=datetime.now(timezone.utc) - timedelta(days=8), updated_at=OLD),
    "no_mark": lambda w: setattr(w, "pos", []),
}


@pytest.mark.parametrize("name", sorted(BLOCK))
def test_refused_means_no_order_and_row_untouched(w, name):
    BLOCK[name](w)
    w.db.commit()
    before = w.child.status
    for fn in (lambda: CR.check(w.db, w.child.id, user_id=w.u.id, make_service=w.service), w.retry):
        with pytest.raises(CR.CopyRetryRefused) as ei:
            fn()
        assert "SECRET" not in str(ei.value)
    w.db.refresh(w.child)
    assert w.placed == [] and w.child.status == before


def test_other_user_and_kill_switch_refused(w):
    from app.models.account_kill_switch import AccountKillSwitch
    with pytest.raises(CR.CopyRetryRefused):
        w.retry(user_id=w.u.id + 1)
    w.db.add(AccountKillSwitch(exchange_account_id=w.sub.id, is_enabled=True))
    w.db.commit()
    with pytest.raises(CR.CopyRetryRefused):
        w.retry()
    assert w.placed == []


def test_opposite_side_position_is_allowed(w):
    w.pos = FLAT + [{"symbol": "CPYUSDT", "positionSide": "LONG", "positionAmt": "9", "markPrice": "0.15"}]
    w.retry()
    assert len(w.placed) == 1


def test_rejected_and_cancelled_history_is_allowed(w):
    w.history = [{"side": "SELL", "positionSide": "SHORT", "status": "CANCELED", "executedQty": "0"},
                 {"side": "BUY", "positionSide": "LONG", "status": "FILLED", "executedQty": "5"}]
    w.retry()
    assert len(w.placed) == 1


def test_parent_closed_during_check_means_no_order(w):
    """거래소를 확인하는 사이 주 계정이 끝나면 주문하지 않고 FAILED 로 되돌린다."""
    w.before = lambda: w.db.execute(update(SI).where(SI.id == w.parent.id).values(status="COMPLETED")
                                    .execution_options(synchronize_session=False))
    with pytest.raises(CR.CopyRetryRefused, match="보유 중일 때만"):
        w.retry()
    w.db.refresh(w.child)
    assert w.placed == [] and w.child.status == "FAILED"


def test_stopped_never_entered_can_retry(w):
    w.child.status, w.child.stopped_at, w.child.updated_at = "STOPPED", OLD, OLD
    w.db.commit()
    w.retry()
    w.db.refresh(w.child)
    assert len(w.placed) == 1 and w.child.stopped_at is None


def test_concurrent_click_only_one_wins(w):
    """확인과 차지 사이에 다른 요청이 먼저 상태를 바꾸면 주문하지 않는다."""
    def other():
        w.db.execute(update(SI).where(SI.id == w.child.id).values(updated_at=datetime.now(timezone.utc))
                     .execution_options(synchronize_session=False))
    w.before = other
    with pytest.raises(CR.CopyRetryRefused, match="이미 처리 중"):
        w.retry()
    assert w.placed == []


def test_order_failure_goes_back_to_failed_then_cooldown(w):
    from app.integrations.binance.client import BinanceAPIError
    w.error = BinanceAPIError("status=400 signature=SECRET", code=-2019)
    with pytest.raises(CR.CopyRetryFailed) as ei:
        w.retry()
    assert "-2019" in str(ei.value) and "SECRET" not in str(ei.value)
    w.db.refresh(w.child)
    assert w.child.status == "FAILED"
    w.error = None
    with pytest.raises(CR.CopyRetryRefused, match="60초"):
        w.retry()
    assert len(w.placed) == 1
    later = datetime.now(timezone.utc) + timedelta(seconds=CR.COOLDOWN_SECONDS + 5)
    w.retry(now=later)
    assert len(w.placed) == 2


def test_failure_after_fill_is_not_marked_failed(w):
    def svc(keys):
        s = w.service(keys)

        def fill(sid, origin, force_market=False):
            c = w.db.get(SI, sid)
            c.status, c.current_stage, c.current_position_qty = "STAGE1_OPEN", 1, Decimal("-6666")
            w.db.commit()
            raise RuntimeError("after fill")
        s.start_stage1 = fill
        return s
    with pytest.raises(CR.CopyRetryFailed):
        CR.retry(w.db, w.child.id, user_id=w.u.id, expected_capital="500", make_service=svc)
    w.db.refresh(w.child)
    assert w.child.status == "STAGE1_OPEN"


def test_in_flight_retry_is_not_reported_as_stuck(w):
    w.child.status, w.child.updated_at = "WAITING", datetime.now(timezone.utc)
    w.db.commit()
    assert CO.stuck_children_once(w.db)["stuck"] == 0


def test_why_hides_signed_url():
    from app.services.execution_service import PreflightCheckFailed
    assert CR._why(PreflightCheckFailed("증거금 부족")) == "증거금 부족"
    assert CR._why(ValueError("apiKey=SECRET")) == "ValueError"
    assert "Kill-Switch" in CR._why(ValueError("Account kill-switch is enabled; x"))
    assert CR._why(ValueError("현재가 조회 실패: https://x?signature=SECRET")) == "ValueError"


def test_real_execution_service_payload(w, monkeypatch):
    """진짜 ExecutionService 주문 본문 — 시장가 · 정수 수량 · 자동매매 중단 중에도 급등 정점 예외 판정은 원래 길."""
    from app.services.execution_service import ExecutionService
    sent = []

    class _Ad:
        def place_order(self, payload):
            sent.append(payload)
            return {"orderId": 1, "status": "NEW"}
    for n in ("_assert_symbol_allowed", "ensure_isolated_margin", "apply_leverage"):
        monkeypatch.setattr(ExecutionService, n, lambda self, s: None)
    monkeypatch.setattr(ExecutionService, "_preflight_entry_market_check", lambda self, *a, **k: None)
    monkeypatch.setattr(ExecutionService, "_fetch_current_mark_price", lambda self, s: Decimal("0.15"))

    def mk(keys):
        svc = ExecutionService(w.db, **keys)
        svc.client = w.service(keys).client
        svc.execution_router = type("R", (), {"route_for_type": lambda self, t: _Ad()})()
        return svc
    CR.retry(w.db, w.child.id, user_id=w.u.id, expected_capital="500", make_service=mk)
    assert len(sent) == 1 and sent[0]["type"] == "MARKET" and sent[0]["side"] == "SELL" and sent[0]["positionSide"] == "SHORT"
    assert Decimal(sent[0]["quantity"]) == Decimal("6666")
    w.db.refresh(w.child)
    assert w.child.status == "STAGE1_OPEN_PENDING" and w.child.current_stage == 1
    n = w.db.execute(select(SI).where(SI.copy_parent_id.is_not(None))).scalars().all()
    assert len(n) == 1      # 자식이 또 복제를 만들지 않음


def test_api_maps_errors(w, monkeypatch):
    from app.api.v1.strategies import router
    from app.api.v1.strategies.copy_retry import CopyRetryRequest, copy_retry, copy_retry_check
    paths = {(r.path, m) for r in router.routes for m in getattr(r, "methods", ())}
    assert {("/strategies/{strategy_id}/copy-retry", "GET"), ("/strategies/{strategy_id}/copy-retry", "POST")} <= paths
    monkeypatch.setattr(CO, "mode_on", lambda db: False)
    body = CopyRetryRequest(expected_capital="500")
    for fn, kw in ((copy_retry, {"payload": body}), (copy_retry_check, {})):
        with pytest.raises(HTTPException) as ei:
            fn(w.child.id, db=w.db, user_id=w.u.id, **kw)
        assert ei.value.status_code == 409 and "꺼져" in ei.value.detail
