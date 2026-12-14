"""Fix 544 — 관제실 실적 한 줄: 끝난 i4 실주문만 센다(열림·체결 없음·다른 가족 제외)."""
from decimal import Decimal

from app.workers import pump_flip_i4_live_worker as LW


def test_record_counts_only_finished_fills(db_session, make_template, make_strategy):
    def add(pnl, status="COMPLETED", stage=1, sig="pumpflipi4", origin="auto_pumpflipi4"):
        s = make_strategy(symbol_str="BTCUSDT", side="SHORT", status=status, current_position_qty=Decimal("0"), avg_entry_price=Decimal("100"),
                          leverage=2, template=make_template(), current_stage=stage)
        s.entry_signal, s.entry_origin, s.realized_pnl = sig, origin, Decimal(str(pnl))
        db_session.commit()
    add(156); add(150); add(-805, status="STOPPED")
    add(0, status="STOPPED"); add(0, status="STOPPED", stage=0); add(50, status="TP1_DONE_PARTIAL"); add(99, sig="pumpflip", origin="auto_pumpflip")
    assert LW.record(db_session) == {"n": 3, "wins": 2, "sum": -499.0}
