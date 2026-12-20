"""Fix 578 — 종료 버튼이 먼저 STOPPED 로 확정한 뒤 체결 알림이 와도 STOPPED 그대로.

실제 사례 #4698 CLOUSDT (2026-12-20): 03:00:43.39 Fix 566 이 STOPPED 확정 → 0.1초 뒤 user-stream 이
EXIT FILLED 를 처리하며 REENTRY_READY 로 덮어썼다. 종료 직전 상태는 유한하므로 모두 돌려 본다.
불변식: 종료된 전략(STOPPED)은 늦은 체결 알림으로 재진입 대기가 되지 않는다.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest

from app.models.order import Order
from app.services import stop_fast
from app.services.stream_service import StreamService
from tests.integration.test_exit_full_close_mismatch_guard import _no_external_side_effects  # noqa: F401

STOPPED_AT = datetime(2026, 12, 20, 3, 0, 43, tzinfo=timezone.utc)


def _make(db, make_template, make_strategy, status, side="SHORT", qty="245", **kw):
    sign = "-" if side == "SHORT" else ""
    s = make_strategy(symbol_str="DYDXUSDT", side=side, status=status, current_position_qty=Decimal(f"{sign}{qty}"),
                      avg_entry_price=Decimal("0.204"), template=make_template())
    for k, v in kw.items():
        setattr(s, k, v)
    o = Order(strategy_instance_id=s.id, stage_no=None, purpose="EXIT", symbol="DYDXUSDT",
              side="BUY" if side == "SHORT" else "SELL", position_side=side, order_type="MARKET", time_in_force=None,
              client_order_id=f"t578-{s.id}", exchange_order_id="ex-578", orig_qty=Decimal("245"), executed_qty=Decimal("0"),
              avg_price=Decimal("0.21"), price=Decimal("0.21"), status="NEW")
    db.add(o)
    db.commit()
    return s, o


def _fill(db, o, left="0"):
    with patch.object(StreamService, "_fetch_actual_position_qty", return_value=Decimal(left)):
        StreamService(db).handle_order_trade_update({"o": {
            "c": o.client_order_id, "i": o.exchange_order_id, "s": "DYDXUSDT", "S": o.side, "ps": o.position_side,
            "o": "MARKET", "X": "FILLED", "x": "TRADE", "q": "245", "z": "245", "ap": "0.21"}})


@pytest.mark.parametrize("side", ["SHORT", "LONG"])
@pytest.mark.parametrize("retry", [False, True])
def test_late_fill_keeps_stopped(db_session, make_template, make_strategy, side, retry):
    s, o = _make(db_session, make_template, make_strategy, "STOPPED", side, "0",
                 stopped_at=STOPPED_AT, retry_after_liquidation_enabled=retry)
    _fill(db_session, o)
    db_session.refresh(s); db_session.refresh(o)
    assert s.status == "STOPPED"
    assert s.reentry_ready is False
    assert s.stopped_at.replace(tzinfo=timezone.utc) == STOPPED_AT      # 종료 시각도 그대로
    assert o.status == "FILLED"                                         # 체결·손익 기록은 계속된다
    assert Decimal(str(s.realized_pnl or 0)) != 0
    assert s.last_liquidation_price == Decimal("0.21")


@pytest.mark.parametrize("fill_first", [False, True])
def test_stop_button_and_fill_in_either_order(db_session, make_template, make_strategy, fill_first):
    s, o = _make(db_session, make_template, make_strategy, "STOPPING")
    client = MagicMock()
    client.get_position_risk.return_value = [{"positionSide": "SHORT", "positionAmt": "0"}]
    fast = lambda: stop_fast.finalize_if_flat(db_session, client, s, sleep=lambda _x: None, check_at=(0.0,))  # noqa: E731
    if fill_first:
        _fill(db_session, o); db_session.commit(); fast()
    else:
        assert fast() is True
        _fill(db_session, o)
    db_session.commit(); db_session.refresh(s)
    assert s.status == "STOPPED"
    assert s.reentry_ready is False
    assert s.current_position_qty == 0


@pytest.mark.parametrize("status,want", [("STAGE1_OPEN", "REENTRY_READY"), ("STOPPING", "STOPPED"), ("COMPLETED", "COMPLETED")])
def test_other_states_unchanged(db_session, make_template, make_strategy, status, want):
    s, o = _make(db_session, make_template, make_strategy, status)
    _fill(db_session, o)
    db_session.refresh(s)
    assert s.status == want
