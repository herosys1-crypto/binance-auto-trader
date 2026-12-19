"""Fix 573 — DB 로 보는 두 방어: 같은 신호의 실주문 기록 · 대기 폭을 바꾼 시각."""
from datetime import datetime, timezone

from app.models.system_setting import SystemSetting
from app.services import pump_flip_live as L
from app.workers import pump_flip_wait_worker as WW


def test_already_bought_reads_real_rows(db_session, make_strategy):
    si = make_strategy(symbol_str="PUMPUSDT", side="SHORT", status="STAGE1_OPEN")
    si.entry_signal, si.entry_signal_meta, si.current_stage = L.SIGNAL, {"sig_t": 1000}, 1
    db_session.commit()
    assert WW.already_bought(db_session, "PUMPUSDT", 1000) is True
    assert WW.already_bought(db_session, "PUMPUSDT", 2000) is False and WW.already_bought(db_session, "OTHERUSDT", 1000) is False
    si.status = "COMPLETED"; db_session.commit()
    assert WW.already_bought(db_session, "PUMPUSDT", 1000) is True          # 들어갔다 끝난 신호도 다시 사지 않는다
    si.status, si.current_stage = "STOPPED", 0; db_session.commit()
    assert WW.already_bought(db_session, "PUMPUSDT", 1000) is False         # 주문 없이 멈춘 것은 산 것이 아니다


def test_changed_ms(db_session):
    assert WW._changed_ms(db_session) == 0
    at = datetime(2026, 12, 20, 1, 2, 3, tzinfo=timezone.utc)
    db_session.add(SystemSetting(key=L.S_WAIT, value="7", updated_at=at)); db_session.commit()
    assert WW._changed_ms(db_session) == int(at.timestamp() * 1000)
