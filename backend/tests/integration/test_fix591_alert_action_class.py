"""Fix 591 — 하트비트·일일 보고·상태판이 「사람 조치」만 주의로 센다."""
from __future__ import annotations

from unittest.mock import patch

import pytest
from sqlalchemy import select

from app.models.notification import Notification
from app.models.risk_event import RiskEvent


@pytest.fixture
def patched_hb_session(monkeypatch, engine):
    from sqlalchemy.orm import sessionmaker
    fac = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    monkeypatch.setattr("app.workers.heartbeat_worker.SessionLocal", fac)
    return fac


def _add(db, sid, et, sev, n=1):
    for _ in range(n):
        db.add(RiskEvent(strategy_instance_id=sid, event_type=et, severity=sev,
                         title=f"{et} t", message="m", event_payload={}))
    db.commit()


@pytest.fixture
def sid(make_template, make_strategy):
    return make_strategy(symbol_str="ETHUSDT", side="SHORT", status="RUNNING", template=make_template()).id


def _heartbeat(db):
    from app.workers import heartbeat_worker
    heartbeat_worker.run_heartbeat_once()
    n = db.execute(select(Notification).where(Notification.title.like("%[System Heartbeat]%"))).scalars().all()
    assert len(n) == 1
    return n[0]


class TestHeartbeat:
    def test_liquidation_and_sl80_critical_only_is_healthy(self, db_session, sid, patched_hb_session):
        _add(db_session, sid, "LIQUIDATION_RISK_ALERT", "CRITICAL", 5)
        _add(db_session, sid, "SL_PROGRESS_80PCT_REACHED", "CRITICAL", 2)
        _add(db_session, sid, "STOP_LOSS_TRIGGERED", "CRITICAL")
        n = _heartbeat(db_session)
        assert "💚" in n.title and "정상" in n.title
        assert "사람 조치: 0" in n.body
        assert "CRITICAL 기록: 8건" in n.body

    def test_human_type_with_warn_severity_is_unhealthy(self, db_session, sid, patched_hb_session):
        _add(db_session, sid, "STOPPING_STUCK_DETECTED", "WARN")
        n = _heartbeat(db_session)
        assert "⚠️" in n.title and "주의 필요" in n.title
        assert "사람 조치: 1건" in n.body

    def test_unknown_type_is_unhealthy(self, db_session, sid, patched_hb_session):
        _add(db_session, sid, "BRAND_NEW_FAILURE_TYPE", "INFO")
        n = _heartbeat(db_session)
        assert "주의 필요" in n.title

    def test_tp_audit_critical_is_unhealthy_but_info_is_not(self, db_session, sid, patched_hb_session):
        _add(db_session, sid, "TP_EXECUTION_AUDIT", "INFO", 3)
        assert "💚" in _heartbeat(db_session).title


class TestTpAuditCritical:
    def test_tp_audit_critical(self, db_session, sid, patched_hb_session):
        _add(db_session, sid, "TP_EXECUTION_AUDIT", "CRITICAL")
        assert "주의 필요" in _heartbeat(db_session).title


def _daily(db, patched):
    from app.services import notification_service as ns_mod
    from app.workers.daily_report_worker import run_daily_report_once
    sent = []
    orig = ns_mod.NotificationService.send_system_alert

    def cap(self, *, title, body, **kw):
        sent.append((title, body))
        return orig(self, title=title, body=body, **kw)

    with patch.object(ns_mod.NotificationService, "send_system_alert", cap):
        run_daily_report_once()
    assert len(sent) == 1
    return sent[0]


class TestDailyReport:
    def test_noise_only_needs_no_review(self, db_session, sid, patched_sessionlocal):
        _add(db_session, sid, "LIQUIDATION_RISK_ALERT", "CRITICAL", 4)
        _add(db_session, sid, "FORCE_STOP_LOSS_TRIGGERED", "CRITICAL")
        title, body = _daily(db_session, patched_sessionlocal)
        assert "CRITICAL: 5건" in body  # 저장 등급 건수는 그대로 보임
        assert "검토 필요 없음" in body
        assert "즉시 확인" not in body
        assert "📊" in title
        assert "LIQUIDATION_RISK_ALERT (경고)" in body
        assert "분류: 사람 조치 0 · 경고 4 · 자동 처리 1 · 정보 0 · 일시 오류 0" in body

    def test_warn_human_is_counted(self, db_session, sid, patched_sessionlocal):
        _add(db_session, sid, "PREFLIGHT_BLOCKED", "WARN", 2)
        title, body = _daily(db_session, patched_sessionlocal)
        assert "검토 필요: 2건" in body
        assert "사람 조치 2건 — 즉시 확인" in body
        assert "⚠️" in title


    def test_by_severity_type_marked_human_if_any_human(self, db_session, sid, patched_sessionlocal):
        _add(db_session, sid, "TP_EXECUTION_AUDIT", "CRITICAL")
        _add(db_session, sid, "TP_EXECUTION_AUDIT", "INFO", 2)
        title, body = _daily(db_session, patched_sessionlocal)
        assert "검토 필요: 1건" in body
        assert "3건  TP_EXECUTION_AUDIT\n" in body + "\n"  # 사람 조치 섞이면 표식 없음
        assert "TP_EXECUTION_AUDIT (자동 처리)" not in body


class TestSystemStatusAndDashboard:
    def test_status_lists_only_human(self, db_session, sid):
        from app.api.v1.admin.system import get_system_status
        _add(db_session, sid, "LIQUIDATION_RISK_ALERT", "CRITICAL", 3)
        r = get_system_status(db=db_session, user_id=1)
        assert r["critical_events_recent"] == []
        assert r["human_action_count"] == 0
        assert r["critical_count_raw"] == 3
        assert r["is_healthy"] is True  # 청산 경보만 = 정상
        _add(db_session, sid, "EMERGENCY_CLOSE_PLACE_FAILED", "ERROR")
        r = get_system_status(db=db_session, user_id=1)
        assert [e["event_type"] for e in r["critical_events_recent"]] == ["EMERGENCY_CLOSE_PLACE_FAILED"]
        assert r["critical_events_recent"][0]["severity"] == "ERROR"
        assert r["human_action_count"] == 1
        assert r["is_healthy"] is False

    def test_status_caps_list_but_counts_all(self, db_session, sid):
        from app.api.v1.admin.system import get_system_status
        _add(db_session, sid, "PREFLIGHT_BLOCKED", "WARN", 25)
        r = get_system_status(db=db_session, user_id=1)
        assert len(r["critical_events_recent"]) == 20
        assert r["human_action_count"] == 25
        assert r["is_healthy"] is False  # WARN 등급이어도 사람 조치 종류 = 주의

    def test_dashboard_noise_only_is_healthy(self, db_session, sid):
        from app.api.v1.admin.system import get_health_dashboard
        _add(db_session, sid, "LIQUIDATION_RISK_ALERT", "CRITICAL", 3)
        _add(db_session, sid, "STOP_LOSS_TRIGGERED", "CRITICAL")
        r = get_health_dashboard(hours=24, db=db_session, user_id=1)
        assert r["action_needed"]["count"] == 0
        assert r["is_healthy"] is True

    def test_dashboard_tp_audit_marker_order_independent(self, db_session, sid):
        from app.api.v1.admin.system import get_health_dashboard
        _add(db_session, sid, "TP_EXECUTION_AUDIT", "INFO")
        _add(db_session, sid, "TP_EXECUTION_AUDIT", "WARN")
        r = get_health_dashboard(hours=24, db=db_session, user_id=1)
        top = {t["event_type"]: t for t in r["events"]["top_5"]}
        assert top["TP_EXECUTION_AUDIT"]["action_class"] == "WARN"
        assert r["is_healthy"] is True

    def test_dashboard(self, db_session, sid):
        from app.api.v1.admin.system import get_health_dashboard
        _add(db_session, sid, "LIQUIDATION_RISK_ALERT", "CRITICAL", 3)
        _add(db_session, sid, "ZOMBIE_ORPHAN_EXCHANGE_POSITION", "WARN")
        r = get_health_dashboard(hours=24, db=db_session, user_id=1)
        assert r["action_needed"]["count"] == 1
        assert [i["event_type"] for i in r["action_needed"]["items"]] == ["ZOMBIE_ORPHAN_EXCHANGE_POSITION"]
        assert r["events"]["by_action_class"] == {"WARN": 3, "HUMAN": 1}
        top = {t["event_type"]: t for t in r["events"]["top_5"]}
        assert top["LIQUIDATION_RISK_ALERT"]["is_benign"] is True
        assert top["LIQUIDATION_RISK_ALERT"]["action_class"] == "WARN"
        assert top["ZOMBIE_ORPHAN_EXCHANGE_POSITION"]["is_benign"] is False
        assert r["is_healthy"] is False
        assert any("사람 조치 1건" in x for x in r["recommendations"])
