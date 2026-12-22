"""Heartbeat worker — 24/7 운영 신뢰성 알림.

배경 (2026-05-07 사용자 운영 요청):
VPS 에서 24/7 운영 중 시스템이 정상인지 사용자가 알 수 있는 정기 신호 필요.
ngrok 폐지 + 노트북 종료 후 시스템 상태 가시성이 떨어지는 문제 해결.

동작:
- 6시간마다 1회 텔레그램 「💚 [System Heartbeat]」 알림 발송
- 메시지에 다음 포함:
  * 활성 strategy 수 / 활성 KS 수 / 좀비 stuck 카운트
  * 최근 1시간 「사람 조치」 RiskEvent 수 (Fix 591 — 종류별 조치 분류표 기준)
  * 직전 6시간 텔레그램 발송 (SENT/FAILED) 카운트
- 시스템 정상이면 「✅」, 문제 있으면 「⚠️」

설정:
- settings.heartbeat_interval_hours (default 6, 0/None 이면 비활성)
- 비활성 시 worker 자체가 no-op (스케줄러 등록 안 함)
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.strategy_status import TERMINAL_STATUSES
from app.models.account_kill_switch import AccountKillSwitch
from app.models.notification import Notification
from app.models.risk_event import RiskEvent
from app.models.strategy_instance import StrategyInstance

logger = logging.getLogger(__name__)


def run_heartbeat_once() -> None:
    """6시간마다 1회 — 시스템 상태 요약 텔레그램 발송."""
    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        cutoff_1h = now - timedelta(hours=1)
        cutoff_6h = now - timedelta(hours=6)

        # 1) 활성 strategy 수
        active_count = db.execute(
            select(func.count())
            .select_from(StrategyInstance)
            .where(StrategyInstance.status.notin_(TERMINAL_STATUSES))
            .where(StrategyInstance.is_archived.is_(False))
        ).scalar() or 0

        # 2) 활성 Kill-Switch
        ks_active = db.execute(
            select(func.count())
            .select_from(AccountKillSwitch)
            .where(AccountKillSwitch.is_enabled.is_(True))
        ).scalar() or 0

        # 3) 최근 1시간 CRITICAL RiskEvent
        # 🚨 2026-07-24 v127 HIGH fix: severity 필드로 검색 (event_type 아님!)
        # 옛 silent bug: event_type LIKE '%CRITICAL%' → 대부분 event_type = ZOMBIE_GUARDIAN, LIQUIDATION_RISK_ALERT 등
        # = CRITICAL 단어 미포함 → 항상 recent_critical=0 → 「💚 정상」 → 실제 사고도 초록! silent 신뢰 유도!
        # 🚨 2026-12-22 Fix 591: 저장 등급 CRITICAL 대신 종류별 조치 분류표의 「사람 조치」만 센다.
        # 30일 실측: CRITICAL 있는 시간 88% (청산 위험 경보가 독차지) vs 사람 조치 있는 시간 7%.
        # 모르는 새 종류는 사람 조치로 센다(조용히 묻히지 않게). CRITICAL 건수는 참고 줄로 남긴다.
        from app.services.risk_event_action_class import needs_human
        recent_rows = db.execute(
            select(RiskEvent.event_type, RiskEvent.severity)
            .where(RiskEvent.created_at >= cutoff_1h)
        ).all()
        recent_critical = sum(1 for _et, sev in recent_rows if sev == "CRITICAL")
        recent_human = sum(1 for et, sev in recent_rows if needs_human(et, sev))

        # 4) 직전 6시간 알림 발송 통계
        sent_count = db.execute(
            select(func.count())
            .select_from(Notification)
            .where(Notification.send_status == "SENT")
            .where(Notification.created_at >= cutoff_6h)
        ).scalar() or 0
        failed_count = db.execute(
            select(func.count())
            .select_from(Notification)
            .where(Notification.send_status == "FAILED")
            .where(Notification.created_at >= cutoff_6h)
        ).scalar() or 0

        is_healthy = ks_active == 0 and recent_human == 0
        status_emoji = "💚" if is_healthy else "⚠️"
        status_text = "정상" if is_healthy else "주의 필요"

        title = f"{status_emoji} [System Heartbeat] {status_text}"
        body = "\n".join([
            f"⏱ 시각        : {now.strftime('%Y-%m-%d %H:%M UTC')}",
            f"📊 활성 strategy : {active_count}",
            f"🔒 Kill-Switch  : {ks_active}건 활성" if ks_active else "🔒 Kill-Switch  : 모두 비활성 ✓",
            f"🚨 최근 1h 사람 조치: {recent_human}건" if recent_human else "🚨 최근 1h 사람 조치: 0",
            f"ℹ️ 최근 1h CRITICAL 기록: {recent_critical}건 (청산 위험 경보 등 포함)",
            f"📨 6h 알림: {sent_count} sent / {failed_count} failed",
        ])

        from app.services.notification_service import NotificationService
        NotificationService(db).send_system_alert(title=title, body=body)
        logger.info(
            "Heartbeat sent: active=%s ks=%s human=%s critical=%s sent=%s failed=%s",
            active_count, ks_active, recent_human, recent_critical, sent_count, failed_count,
        )
    except Exception as e:
        logger.exception("Heartbeat send failed: %s", e)
    finally:
        db.close()


__all__ = ["run_heartbeat_once"]
