"""Fix 566 실제 DB(sqlite) — 조건부 UPDATE 는 STOPPING 일 때 한 번만 이긴다."""
from decimal import Decimal
from datetime import datetime, timezone

from app.models.risk_event import RiskEvent
from app.services import stop_fast as SF


class Cl:
    def __init__(self, rows): self.rows = rows; self.cancels = 0
    def get_position_risk(self, symbol): return self.rows
    def cancel_all_orders(self, symbol): self.cancels += 1


def test_real_claim_once(db_session, make_strategy):
    s = make_strategy(symbol_str="CLOUSDT", side="SHORT", status="STOPPING", current_position_qty=Decimal("0"))
    now = datetime.now(timezone.utc)
    assert SF._claim_stopped(db_session, s, now) is True
    assert SF._claim_stopped(db_session, s, now) is False          # 두 번째(다른 경로) 는 진다
    db_session.commit(); db_session.refresh(s)
    assert s.status == "STOPPED" and s.stopped_at is not None


def test_finalize_end_to_end(db_session, make_strategy):
    s = make_strategy(symbol_str="CLOUSDT", side="SHORT", status="STOPPING", current_position_qty=Decimal("3"))
    cl = Cl([{"positionSide": "SHORT", "positionAmt": "0"}, {"positionSide": "LONG", "positionAmt": "7"}])
    assert SF.finalize_if_flat(db_session, cl, s, sleep=lambda x: None) is True
    db_session.refresh(s)
    assert s.status == "STOPPED" and s.current_position_qty == 0 and cl.cancels == 1
    assert db_session.query(RiskEvent).filter(RiskEvent.event_type == SF.EVENT).count() == 1


def test_not_stopping_untouched(db_session, make_strategy):
    s = make_strategy(symbol_str="CLOUSDT", side="SHORT", status="STAGE1_OPEN", current_position_qty=Decimal("3"))
    cl = Cl([{"positionSide": "SHORT", "positionAmt": "0"}])
    assert SF.finalize_if_flat(db_session, cl, s, sleep=lambda x: None) is False
    db_session.refresh(s)
    assert s.status == "STAGE1_OPEN" and cl.cancels == 0
