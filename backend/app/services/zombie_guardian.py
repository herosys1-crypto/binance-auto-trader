"""Zombie Guardian — 좀비 strategy 통합 방어/감지/강제종료.

좀비 정의:
  - DB 의 strategy 상태와 거래소 실제 포지션이 일치하지 않는 모든 케이스
  - 또는 같은 거래소 포지션을 두 strategy 가 점유하는 케이스

본 모듈이 다루는 6가지 패턴:
  A. STOPPING stuck             — 「수동 정지」 후 청산 미완료
  B. *_OPEN_PENDING stuck       — LIMIT 진입 후 stream 이벤트 누락
  C. *_OPEN orphan              — DB 는 OPEN 인데 거래소 포지션 0 (외부 청산 등)
  D. 중복 active                 — 같은 (acc, sym, side) 에 active 2개+ (race)
  E. status-qty 불일치           — STOPPED/COMPLETED 인데 current_position_qty ≠ 0
  F. orphan exchange position   — 거래소엔 포지션 있는데 DB 매칭 active 없음

처리 정책:
  Phase 1 (자동 회복) — A/B/C/D/E 는 한 사이클 안에 자동 정리
  Phase 2 (안전망)    — 자동 회복 실패 시 (N 사이클 stuck) 또는 F 발생 시:
    1) 해당 strategy 강제 STOPPED + qty=0
    2) AccountKillSwitch.trigger()  → 신규 주문 차단
    3) Telegram CRITICAL 알림 + RiskEvent CRITICAL 기록
    4) 대시보드 배너 (frontend 가 RiskEvent CRITICAL 을 표시)

Redis 키:
  zombie:stuck_count:{strategy_id}  — 연속 mismatch 카운트 (TTL 5분)
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.api_backoff import is_account_banned, maybe_record_ban_from_exc
from app.core.sentry import capture_strategy_event
from app.core.strategy_status import (
    ACTIVE_LIKE,
    ACTIVE_WAITING,
    ACTIVE_WITH_POSITION,
    MANUAL_CLEANUP_REQUIRED,
    TERMINAL_STATUSES,
)
from app.models.account_kill_switch import AccountKillSwitch   # Fix 221
from app.models.exchange_account import ExchangeAccount
from app.models.risk_event import RiskEvent
from app.models.strategy_instance import StrategyInstance
from app.observability.metrics import position_reconcile_total
from app.services.account_kill_switch_service import AccountKillSwitchService
from app.services.notification_service import NotificationService

logger = logging.getLogger(__name__)


# ===== 상태 분류 (2026-05-14 Phase 1: app.core.strategy_status 로 centralize) =====
# 이전엔 여기에 inline 으로 4곳 다 같은 패턴이 흩어져 있었고 (zombie / reconcile / daily_loss / orchestrator),
# 5-06 TP10 확장 시 3곳 누락 → recurring bug. 이제 1곳에서 single source.
# 변경 시 app/core/strategy_status.py 만 수정하면 모든 worker 자동 반영.
__all__ = ["ACTIVE_WITH_POSITION", "ACTIVE_WAITING", "ACTIVE_LIKE", "TERMINAL_STATUSES"]


# ===== Redis 키 =====
STUCK_COUNT_KEY = "zombie:stuck_count:{strategy_id}"
STUCK_COUNT_TTL_SEC = 300  # 5분 (10 cycles 헤드룸)
STUCK_THRESHOLD = 5         # 5 사이클 (~2.5분) 연속 mismatch 시 escalate


# ═══════════════════════════════════════════════════════════════════════
# 🚨 Fix 163 (2026-08-26): orphan dust 임계 + 운영자 ack
#
# 사고: 거래소 CLUSDT SHORT amt=-0.24 (명목가 1 USDT 미만) **하나**가
#       계정 #1 전체의 신규 진입을 막았다. 판정이 `if amt == 0: continue` 뿐이라
#       먼지도 그대로 계정 전체 Kill-Switch 를 발동시켰고, position_reconcile 이
#       2분 주기라 해제해도 2분 뒤 다시 걸렸다 (= 해제 수단이 사실상 없었다).
#
# 정책:
#   - 명목가 < MIN_ORPHAN_NOTIONAL_USDT → WARN + RiskEvent 만. KS 는 걸지 않는다.
#     (Binance 최소 주문 명목가가 보통 5 USDT — 그 미만은 정상 거래로 만들 수 없는 먼지)
#   - 운영자가 ack 한 (symbol, side) → 그동안 KS 보류. 거래소에서 정리할 시간을 준다.
#
# ⚠️ fail-SAFE 방향: markPrice 를 못 구해 명목가를 계산할 수 없으면 **먼지로 보지 않는다**
#    (= KS 발동). 진짜 고아를 조용히 넘기는 것이 훨씬 위험하다.
# ═══════════════════════════════════════════════════════════════════════
MIN_ORPHAN_NOTIONAL_USDT = Decimal("5.0")
ORPHAN_ACK_KEY = "orphan_ack:{symbol}:{side}"
ORPHAN_ACK_TTL_SEC = 21600   # 6h — 운영자가 거래소에서 정리할 시간


def _redis():
    """Redis client. 장애 시 None 반환 (zombie counter 비활성, fail-soft)."""
    try:
        from app.core.redis_client import get_redis_client
        return get_redis_client()
    except Exception as e:
        logger.warning("Zombie Guardian: Redis unavailable, stuck_count disabled: %s", e)
        return None


def ack_orphan(symbol: str, side: str, *, ttl_sec: int = ORPHAN_ACK_TTL_SEC) -> bool:
    """운영자가 이 고아 포지션을 인지했음 → 그동안 Kill-Switch 보류 (Fix 163)."""
    r = _redis()
    if r is None:
        return False
    try:
        r.setex(ORPHAN_ACK_KEY.format(symbol=symbol, side=side), ttl_sec, "1")
        logger.warning("orphan ack: %s %s (%ds 동안 KS 보류)", symbol, side, ttl_sec)
        return True
    except Exception as e:
        logger.warning("orphan ack 실패 %s %s: %s", symbol, side, e)
        return False


def is_orphan_acked(symbol: str, side: str) -> bool:
    """Fix 163 — 운영자 ack 여부. Redis 장애 시 False (= 평소대로 KS 발동)."""
    r = _redis()
    if r is None:
        return False
    try:
        return r.get(ORPHAN_ACK_KEY.format(symbol=symbol, side=side)) is not None
    except Exception:
        return False


def _orphan_notional(p: dict, amt: Decimal) -> Optional[Decimal]:
    """|amt| × markPrice. 구할 수 없으면 None (= 먼지로 보지 않음 = KS 발동)."""
    try:
        mp = p.get("markPrice") or p.get("entryPrice")
        if mp is None or str(mp).strip() == "":
            return None
        v = Decimal(str(mp))
        if v <= 0:
            return None
        return abs(amt) * v
    except Exception:
        return None


def _stuck_inc(strategy_id: int) -> int:
    """연속 mismatch 카운터 증가. 현재 값 반환. Redis 없으면 0."""
    r = _redis()
    if r is None:
        return 0
    key = STUCK_COUNT_KEY.format(strategy_id=strategy_id)
    try:
        n = r.incr(key)
        r.expire(key, STUCK_COUNT_TTL_SEC)
        return int(n)
    except Exception:
        return 0


def _stuck_clear(strategy_id: int) -> None:
    """카운터 리셋 (정합성 회복 시)."""
    r = _redis()
    if r is None:
        return
    try:
        r.delete(STUCK_COUNT_KEY.format(strategy_id=strategy_id))
    except Exception:
        pass


def any_stuck_strategy() -> bool | None:
    """지금 **연속 불일치 카운터가 남은 전략**이 하나라도 있는가.

    Returns:
        True/False. Redis 를 못 읽으면 **None** — 호출자는 「모른다」로 다뤄야 한다.

    🚨 None 을 False 로 바꾸지 마라. 「모르는데 없다고 치고」 Kill-Switch 를 푸는 것이
       가장 위험하다. 자동 해제는 **확실히 0건일 때만** 한다.
    """
    r = _redis()
    if r is None:
        return None
    try:
        pat = STUCK_COUNT_KEY.format(strategy_id="*")
        for _ in r.scan_iter(match=pat, count=100):
            return True
        return False
    except Exception as e:
        logger.debug("[Fix339] stuck 카운터 조회 실패: %s", e)
        return None


def maybe_auto_clear_qty_mismatch_ks(db: Session, account_id: int) -> bool:
    """🔓 Fix 339 (2026-09-04): 수량 불일치가 해소되면 Kill-Switch 를 **자동 해제**.

    ## 왜 필요한가 — 같은 사고의 **네 번째**다

    Fix 221 이 자동 해제를 만들었지만 사유가 `ORPHAN_EXCHANGE_POSITION` 하나뿐이었다.
    2026-09-04 05:22, 이번엔 **다른 사유**로 같은 일이 났다:

        reason_code : ZOMBIE:QTY_MISMATCH_PERSISTENT
        사유        : 좀비 strategy #2477 (XMRUSDT SHORT) — 5 cycles 연속 qty 불일치
        규모        : 명목 약 20 USDT (수량 -0.038, 증거금 9.74)
        결과        : 계정 전체가 **5시간 넘게** 잠김. 사장님 수동 「포지션 추가 +500」이
                      400 으로 튕기고, 자동 피라미딩·증거금추가·신규진입이 전부 정지.
                      #2351 SNOWUSDT 는 ROI +17.3% / 카운터 0-2 로 조건을 다 갖추고도 대기.

    그런데 확인해 보니 불일치는 **이미 해소돼 있었다** (DB -0.038 = 거래소 -0.038,
    평단 512.57 = 512.57, 전 계정 17/17 일치). 원인은 사라졌는데 잠금만 남은 것이다.

    발동은 자동인데 **해제만 수동**이라 구조적으로 반복된다 —
    07-21 ACEUSDT / 08-26 CLUSDT / 08-29 INJUSDT / 09-04 XMRUSDT.

    ## 🚨 좁게 연다 (Fix 221 과 같은 원칙)

    아래를 **전부** 만족할 때만 푼다:
      · Kill-Switch 가 켜져 있고
      · 사유가 **정확히** `ZOMBIE:QTY_MISMATCH_PERSISTENT` (사장님 수동/손실한도 등은 손대지 않는다)
      · 연속 불일치 카운터가 남은 전략이 **0건** (Redis 를 못 읽으면 **풀지 않는다**)

    ⚠️ 이 함수는 「거래소 대조」를 다시 하지 않는다. reconcile 이 매 사이클 대조해
       불일치면 카운터를 올리고 해소되면 지우므로, **카운터가 비어 있다 = 최근 사이클에서
       불일치가 없었다** 가 곧 대조 결과다. 여기서 또 거래소를 부르면 8/26 IP ban 위험만 는다.
    """
    from app.models.account_kill_switch import AccountKillSwitch as _KS
    from app.services.account_kill_switch_service import AccountKillSwitchService as _KSS

    try:
        row = db.execute(
            select(_KS).where(_KS.exchange_account_id == account_id)
        ).scalar_one_or_none()
        if row is None or not row.is_enabled:
            return False
        if str(row.reason_code or "") != "ZOMBIE:QTY_MISMATCH_PERSISTENT":
            return False

        stuck = any_stuck_strategy()
        if stuck is not False:      # True(남음) 또는 None(모름) → 풀지 않는다
            logger.debug("[Fix339] 자동 해제 보류 acc=%s (stuck=%s)", account_id, stuck)
            return False

        _KSS(db).clear(account_id)
        logger.warning(
            "[Fix339] 🔓 Kill-Switch 자동 해제 — account #%s: 수량 불일치 해소 "
            "(원 사유: %s / 발동 %s)",
            account_id, row.reason_message, row.triggered_at,
        )
        db.add(RiskEvent(
            event_type="KILL_SWITCH_AUTO_CLEARED",
            severity="WARN",
            title=f"🔓 Kill-Switch 자동 해제 — account #{account_id}",
            message=(
                "수량 불일치가 해소되어 자동 해제했습니다 (Fix 339). "
                f"원 사유: {row.reason_message} / 발동 시각: {row.triggered_at} / "
                "발동은 자동인데 해제만 수동이라 먼지 하나로 계정 전체가 장시간 "
                "멈추는 사고가 네 번 반복됐습니다 (07-21 ACE / 08-26 CL / "
                "08-29 INJ / 09-04 XMR)."
            ),
            event_payload={"account_id": account_id, "reason_code": row.reason_code},
        ))
        db.commit()
        return True
    except Exception as e:
        logger.error("[Fix339] Kill-Switch 자동 해제 실패 acc=%s: %s", account_id, e)
        try:
            db.rollback()
        except Exception:
            pass
        return False


# ============================================================================
# Phase 1 — 자동 회복 (preventive)
# ============================================================================

def pre_pass_dedup(db: Session) -> int:
    """동일 (account, symbol, side) 중복 active → 가장 최근 1개만 남기고 STOPPED.

    반환: 강등된 좀비 strategy 수.
    """
    rows = db.execute(
        select(StrategyInstance)
        .where(StrategyInstance.status.in_(ACTIVE_LIKE))
        .where(StrategyInstance.is_archived.is_(False))  # 2026-05-06 C-full
        .order_by(StrategyInstance.id.desc())
    ).scalars().all()
    seen: dict[tuple, int] = {}
    demoted = 0
    for s in rows:
        key = (s.exchange_account_id, s.symbol, s.side)
        if key not in seen:
            seen[key] = s.id
            continue
        keeper_id = seen[key]
        db.add(RiskEvent(
            strategy_instance_id=s.id,
            event_type="ZOMBIE_DUPLICATE_ACTIVE_DEMOTED",
            severity="WARN",
            title="🧹 동일 심볼+방향 중복 active — 좀비 강등",
            message=(
                f"#{s.id} {s.symbol} {s.side} ({s.status}) — 같은 키에 더 최근 #{keeper_id} 존재. "
                f"이쪽을 STOPPED 로 강등 (거래소 포지션은 #{keeper_id} 가 점유)."
            ),
            event_payload={
                "zombie_strategy_id": s.id,
                "keeper_strategy_id": keeper_id,
                "old_status": s.status,
                "symbol": s.symbol,
                "side": s.side,
            },
        ))
        s.status = "STOPPED"
        s.current_position_qty = Decimal("0")
        if not s.stopped_at:
            s.stopped_at = datetime.now(timezone.utc)
        position_reconcile_total.labels(status="duplicate_zombie_stopped").inc()
        _stuck_clear(s.id)
        demoted += 1
    return demoted


def enforce_terminal_qty_zero(db: Session) -> int:
    """TERMINAL 상태인데 current_position_qty != 0 → qty=0 강제.

    ex) #83 XNYUSDT STOPPED + qty=-60842 같은 케이스. UI/통계 오염 방지.
    """
    rows = db.execute(
        select(StrategyInstance)
        .where(StrategyInstance.status.in_(TERMINAL_STATUSES))
        .where(StrategyInstance.current_position_qty.isnot(None))
    ).scalars().all()
    fixed = 0
    for s in rows:
        try:
            qty = Decimal(str(s.current_position_qty or 0))
        except Exception:
            qty = Decimal("0")
        if qty == 0:
            continue
        db.add(RiskEvent(
            strategy_instance_id=s.id,
            event_type="ZOMBIE_TERMINAL_QTY_RESET",
            severity="INFO",
            title="🧹 종료 상태 qty 잔재 정리",
            message=f"#{s.id} {s.symbol} {s.side} {s.status} — qty {qty} → 0 (UI/통계 정합성 보장)",
            event_payload={
                "strategy_id": s.id, "old_qty": str(qty), "status": s.status,
            },
        ))
        s.current_position_qty = Decimal("0")
        fixed += 1
    return fixed


# ============================================================================
# Phase 2 — 안전망 (escalation)
# ============================================================================

def escalate_stuck_strategy(
    db: Session,
    strategy: StrategyInstance,
    *,
    reason_code: str,
    reason_detail: str,
    exchange_snapshot: Optional[dict] = None,
    preserve_position: bool = False,
) -> None:
    """N 사이클 stuck 좀비 → 강제 종료 + AccountKillSwitch + Telegram CRITICAL.

    호출 후 카운터는 리셋되며, RiskEvent CRITICAL 이 남아 대시보드에서 빨간 배너로 표시.

    ═══════════════════════════════════════════════════════════════════
    🚨 Fix 166 (2026-08-26): preserve_position — 거래소에 포지션이 **살아있는**
    상태에서 STOPPED + qty=0 을 찍으면 **스스로 고아를 만든다.**

    호출부는 2곳인데 성격이 정반대다:
      - reconcile_worker.py:305 PENDING_STUCK_NO_EXCHANGE_POSITION
        → 5 사이클 연속 거래소 매칭 **없음** = 포지션 없음 → STOPPED + qty=0 이 옳다
      - reconcile_worker.py:458 QTY_MISMATCH_PERSISTENT
        → matched ≠ None = 거래소에 포지션이 **있는데** 수량만 다른 경우다.
          그런데도 STOPPED(=TERMINAL) + qty=0 으로 만들면
          ACTIVE_LIKE 매칭이 사라져 그 포지션이 즉시 **고아**가 되고,
          detect_orphan_exchange_positions 가 계정 전체 Kill-Switch 를 건다.
          해제해도 포지션은 그대로라 2분 뒤 또 걸린다 = 무한 루프.

    preserve_position=True 면 MANUAL_CLEANUP_REQUIRED 로 전환한다:
      - ACTIVE_WITH_POSITION 에 속하므로 고아로 오인되지 않는다
      - reconcile 이 MCR 을 stuck 집계에서 제외한다 (reconcile_worker.py:285)
        → 같은 escalate 를 반복하지 않는다
      - qty 는 실제 값을 유지해 운영자가 무엇이 남았는지 볼 수 있다
    ═══════════════════════════════════════════════════════════════════
    """
    old_status = strategy.status
    old_qty = strategy.current_position_qty

    # 1) 강제 종료 — 단, 거래소 포지션이 살아있으면 고아를 만들지 않는다 (Fix 166)
    if preserve_position:
        strategy.status = MANUAL_CLEANUP_REQUIRED
        # qty 는 건드리지 않는다 (실제 잔량 보존 = 운영자가 볼 수 있어야 한다)
    else:
        strategy.status = "STOPPED"
        strategy.current_position_qty = Decimal("0")
        if not strategy.stopped_at:
            strategy.stopped_at = datetime.now(timezone.utc)

    # 2) RiskEvent CRITICAL
    db.add(RiskEvent(
        strategy_instance_id=strategy.id,
        event_type="ZOMBIE_GUARDIAN_FORCE_STOP",
        severity="CRITICAL",
        title=(
            "🚨🔴 좀비 임계 초과 — 수동 정리 대기 + Kill-Switch 발동"
            if preserve_position else
            "🚨🔴 좀비 임계 초과 — 강제종료 + Kill-Switch 발동"
        ),
        message=(
            f"#{strategy.id} {strategy.symbol} {strategy.side} "
            f"({old_status}, qty={old_qty}) — {reason_code}: {reason_detail}. "
            + (
                f"거래소에 포지션이 남아 있어 {MANUAL_CLEANUP_REQUIRED} 로 전환했습니다 "
                "(qty 보존 = 고아 포지션 생성 방지, Fix 166). "
                "거래소에서 정리 후 「수동 청산 처리 완료」를 눌러주세요. "
                if preserve_position else
                "강제 STOPPED + qty=0, "
            )
            + "해당 계정 Kill-Switch 자동 발동."
        ),
        event_payload={
            "strategy_id": strategy.id,
            "old_status": old_status,
            "old_qty": str(old_qty),
            "preserve_position": preserve_position,
            "new_status": strategy.status,
            "reason_code": reason_code,
            "reason_detail": reason_detail,
            "exchange_snapshot": exchange_snapshot,
        },
    ))

    # 3) AccountKillSwitch 자동 발동 (해당 계정 신규 주문 전체 차단)
    try:
        AccountKillSwitchService(db).trigger(
            exchange_account_id=strategy.exchange_account_id,
            reason_code=f"ZOMBIE:{reason_code}",
            reason_message=f"좀비 strategy #{strategy.id} ({strategy.symbol} {strategy.side}) — {reason_detail}",
        )
    except Exception as e:
        logger.error("Zombie Guardian: kill-switch trigger 실패: %s", e)

    # 4) Telegram CRITICAL 알림
    try:
        notif = NotificationService(db)
        title = f"🚨🔴 [좀비 자동 강제종료] #{strategy.id} {strategy.symbol} {strategy.side}"
        body_lines = [
            f"⛔ 사유 코드   : {reason_code}",
            f"📝 상세        : {reason_detail}",
            f"📊 이전 상태   : {old_status}, qty={old_qty}",
            f"✅ 처리        : 강제 STOPPED + qty=0",
            f"🔒 Kill-Switch : 계정 #{strategy.exchange_account_id} 신규 주문 자동 차단됨",
            "",
        ]
        if exchange_snapshot:
            body_lines.append("📋 거래소 실제 포지션 스냅샷:")
            body_lines.append(
                f"   • amt={exchange_snapshot.get('positionAmt')}  "
                f"entry={exchange_snapshot.get('entryPrice')}  "
                f"mark={exchange_snapshot.get('markPrice')}  "
                f"uPnL={exchange_snapshot.get('unRealizedProfit')}"
            )
            body_lines.append("   ⚠️ 거래소 포지션은 자동 청산되지 않음 — 운영자가 직접 확인/처리 필요.")
        body_lines.append("")
        body_lines.append("👉 대시보드에서 거래소 실제 포지션 vs DB 비교 후, Kill-Switch 해제 + 수동 정리 권장.")
        notif.send_system_alert(title=title, body="\n".join(body_lines))
    except Exception as e:
        logger.error("Zombie Guardian: Telegram 알림 실패: %s", e)

    _stuck_clear(strategy.id)
    position_reconcile_total.labels(status="zombie_force_stop_escalation").inc()

    # Sentry 캡처 — 운영 알림 (DSN 설정 시 자동 전송, 미설정 시 no-op).
    capture_strategy_event(
        f"Zombie Guardian force-stop: {reason_code}",
        level="fatal",
        strategy_id=strategy.id, symbol=strategy.symbol, side=strategy.side,
        account_id=strategy.exchange_account_id,
        extras={
            "reason_code": reason_code,
            "reason_detail": reason_detail,
            "old_status": old_status,
            "old_qty": str(old_qty),
            "exchange_snapshot": exchange_snapshot,
        },
        tags={"event_type": "ZOMBIE_GUARDIAN_FORCE_STOP"},
    )


def _bundle_owns(db: Session, account_id: int, symbol: str, side: str, amt) -> bool:
    """🧺 Fix 603: 묶음 장부의 포지션인가. 확인하지 못하면 False = 지금까지처럼 고아로 본다."""
    try:
        from app.services.bundle_live import owns
        with db.begin_nested():                                       # 조회가 실패해도 바깥 고아 감시의 트랜잭션은 살아 있게
            return owns(db, account_id, symbol, side, amt)
    except Exception as e:  # noqa: BLE001
        logger.warning("[Fix603] 묶음 장부 확인 실패: %s", type(e).__name__)
        return False


def detect_orphan_exchange_positions(
    db: Session,
    *,
    decrypt_func,
    positions_cache: dict[int, list[dict]] | None = None,
) -> int:
    """거래소엔 포지션 있는데 DB 에 매칭 active strategy 없음 → CRITICAL 알림 + Kill-Switch.

    이 케이스는 시스템 외부 장애 (사용자가 거래소에서 수동 진입, 또는 DB 손실 등) 의 강한 신호.

    2026-05-09 (rate limit 사후): positions_cache 인자로 main loop 가 이미 fetch 한
    bulk 결과를 받아 같은 cycle 안에서 거래소 호출 중복 제거. 키 = exchange_account_id.
    """
    accounts = db.execute(
        select(ExchangeAccount).where(ExchangeAccount.is_active.is_(True))
    ).scalars().all()
    found = 0
    for acc in accounts:
        # 🚨 Fix 221 (2026-08-30): 이 계정에서 이번 사이클에 orphan 을 찾았는가.
        #   못 찾았고 Kill-Switch 가 orphan 사유로 켜져 있으면 **자동 해제**한다.
        _orphan_here = 0
        try:
            # cache hit 시 거래소 재호출 X (rate limit 부담 감소)
            if positions_cache is not None and acc.id in positions_cache:
                risk = positions_cache[acc.id]
            else:
                from app.integrations.binance.client import BinanceClient
                client = BinanceClient(
                    api_key=decrypt_func(acc.api_key_enc),
                    api_secret=decrypt_func(acc.api_secret_enc),
                    is_testnet=acc.is_testnet,
                )
                # 거래소의 모든 포지션 (positionAmt != 0)
                risk = client.get_position_risk()
            if isinstance(risk, dict):
                risk = [risk]
            for p in risk:
                amt_str = p.get("positionAmt", "0")
                try:
                    amt = Decimal(str(amt_str))
                except Exception:
                    amt = Decimal("0")
                if amt == 0:
                    continue
                symbol = p.get("symbol")
                position_side = p.get("positionSide")
                # DB 에 매칭 active strategy 가 있는지 확인
                #
                # ⚠️ Fix 171 검토 (2026-08-26): 여기엔 is_archived 필터를 **일부러 넣지 않는다**.
                # 헌법 108 은 ACTIVE_LIKE 쿼리에 is_archived=False 를 요구하지만,
                # 그 원칙의 목적은 「보관된 전략이 슬롯/심볼을 점유하지 못하게」다.
                # 이 쿼리는 정반대 방향이다 — **고아인지 판정하는 매칭**이라
                # 필터를 좁히면 매칭이 줄어 **false orphan 이 늘고 계정 전체 Kill-Switch 가
                # 더 자주 걸린다.** (헌법 117 = 같은 패턴이라도 호출부 전제가 다르면 처리도 다르다.)
                # 나머지 8곳은 Fix 171 에서 필터를 추가했고 여기만 남긴 것은 의도다.
                match = db.execute(
                    select(StrategyInstance)
                    .where(StrategyInstance.exchange_account_id == acc.id)
                    .where(StrategyInstance.symbol == symbol)
                    .where(StrategyInstance.side == position_side)
                    .where(StrategyInstance.status.in_(ACTIVE_LIKE))
                    .limit(1)
                ).scalar_one_or_none()
                if match:
                    continue
                # 🧺 Fix 603: 분산 묶음은 전략 인스턴스 없이 자기 장부(bundle_orders)로 포지션을 든다 — 장부 수량 이하면 고아가 아니다.
                if _bundle_owns(db, acc.id, symbol, position_side, amt):
                    continue
                # 2026-05-08 #120 fix: KS 발동 전 transition race 한 번 더 검증.
                # REENTRY_READY 는 exit FILLED 직후 transition status — 거래소 잔량이
                # 아직 정리 안 된 race window 가능. 같은 심볼/방향의 REENTRY_READY
                # strategy 가 최근 5분 내에 있으면 KS 보류 (reconcile 가 다음 cycle 에 정정).
                # STOPPED / COMPLETED / archived 는 정상 종료라 잔량 있으면 진짜 orphan.
                from datetime import datetime, timedelta, timezone
                recent_match = db.execute(
                    select(StrategyInstance)
                    .where(StrategyInstance.exchange_account_id == acc.id)
                    .where(StrategyInstance.symbol == symbol)
                    .where(StrategyInstance.side == position_side)
                    .where(StrategyInstance.is_archived.is_(False))
                    .where(StrategyInstance.status == "REENTRY_READY")
                    .where(StrategyInstance.updated_at >= datetime.now(timezone.utc) - timedelta(minutes=5))
                    .order_by(StrategyInstance.id.desc())
                    .limit(1)
                ).scalar_one_or_none()
                if recent_match:
                    logger.warning(
                        "Orphan candidate %s %s amt=%s: recent strategy #%s (status=%s) — KS 보류 (race window)",
                        symbol, position_side, amt, recent_match.id, recent_match.status,
                    )
                    db.add(RiskEvent(
                        strategy_instance_id=recent_match.id,
                        event_type="ZOMBIE_ORPHAN_RACE_DEFERRED",
                        severity="WARN",
                        title="⚠️ Orphan 후보 — 최근 strategy 매칭으로 KS 보류",
                        message=(
                            f"거래소 {symbol} {position_side} amt={amt} 에 ACTIVE 매칭은 없으나 "
                            f"최근 5분 내 #{recent_match.id} (status={recent_match.status}) 가 같은 종목/방향. "
                            "transition window race 가능성 — KS 보류, 다음 sweep 에 재평가."
                        ),
                        event_payload={"account_id": acc.id, "exchange_snapshot": {
                            "symbol": symbol, "positionSide": position_side,
                            "positionAmt": str(amt),
                        }, "recent_strategy_id": recent_match.id, "recent_status": recent_match.status},
                    ))
                    db.commit()
                    continue  # KS 발동 안 함 — 다음 cycle 재평가
                # ── Fix 163: 먼지 / 운영자 ack 은 Kill-Switch 대상에서 제외 ──
                _notional = _orphan_notional(p, amt)
                _is_dust = _notional is not None and _notional < MIN_ORPHAN_NOTIONAL_USDT
                _acked = is_orphan_acked(symbol, position_side)
                if _is_dust or _acked:
                    _why = (
                        f"명목가 {_notional:.4f} USDT < {MIN_ORPHAN_NOTIONAL_USDT} (먼지)"
                        if _is_dust else "운영자 ack 됨"
                    )
                    logger.warning(
                        "Orphan %s %s amt=%s — Kill-Switch 보류 (%s). 거래소에서 정리 필요.",
                        symbol, position_side, amt, _why,
                    )
                    db.add(RiskEvent(
                        strategy_instance_id=None,
                        event_type="ZOMBIE_ORPHAN_DUST_OR_ACKED",
                        severity="WARN",
                        title="⚠️ 거래소 고아 포지션 — Kill-Switch 보류",
                        message=(
                            f"계정 #{acc.id}: {symbol} {position_side} amt={amt} 에 매칭 전략 없음.\n"
                            f"{_why} → 계정 전체 차단은 하지 않습니다.\n"
                            "거래소에서 해당 잔량을 청산해 주세요 "
                            "(청산 방향 주문은 최소주문금액 제한을 받지 않습니다)."
                        ),
                        event_payload={
                            "account_id": acc.id, "symbol": symbol,
                            "positionSide": position_side, "positionAmt": str(amt),
                            "notional_usdt": (str(_notional) if _notional is not None else None),
                            "dust": _is_dust, "acked": _acked,
                        },
                    ))
                    db.commit()
                    continue
                # 매칭 없음 — orphan exchange position!
                found += 1
                _orphan_here += 1          # Fix 221
                snapshot = {
                    "symbol": symbol,
                    "positionSide": position_side,
                    "positionAmt": p.get("positionAmt"),
                    "entryPrice": p.get("entryPrice"),
                    "markPrice": p.get("markPrice"),
                    "unRealizedProfit": p.get("unRealizedProfit"),
                    "liquidationPrice": p.get("liquidationPrice"),
                }
                db.add(RiskEvent(
                    strategy_instance_id=None,
                    event_type="ZOMBIE_ORPHAN_EXCHANGE_POSITION",
                    severity="CRITICAL",
                    title="🚨🔴 거래소 orphan 포지션 감지 — Kill-Switch 발동",
                    message=(
                        f"계정 #{acc.id}: 거래소에 {symbol} {position_side} 포지션 amt={amt} 있는데 "
                        "DB 에 매칭 active strategy 없음. 외부 진입 또는 DB 손실 의심. "
                        "신규 주문 자동 차단 — 운영자 즉시 확인 필요."
                    ),
                    event_payload={"account_id": acc.id, "exchange_snapshot": snapshot},
                ))
                # AccountKillSwitch 자동 발동
                try:
                    AccountKillSwitchService(db).trigger(
                        exchange_account_id=acc.id,
                        reason_code="ZOMBIE:ORPHAN_EXCHANGE_POSITION",
                        reason_message=(
                            f"거래소 {symbol} {position_side} 포지션 (amt={amt}) 에 매칭 strategy 없음"
                        ),
                    )
                except Exception as e:
                    logger.error("Orphan exchange position: kill-switch 실패: %s", e)
                # Telegram CRITICAL
                try:
                    NotificationService(db).send_system_alert(
                        title=f"🚨🔴 [거래소 Orphan 포지션] account #{acc.id} {symbol} {position_side}",
                        body="\n".join([
                            f"⛔ 거래소엔 포지션 있는데 시스템 active strategy 매칭 없음",
                            f"📊 amt          : {p.get('positionAmt')}",
                            f"💵 entry        : {p.get('entryPrice')}",
                            f"💵 mark         : {p.get('markPrice')}",
                            f"💎 uPnL         : {p.get('unRealizedProfit')}",
                            f"💀 liq          : {p.get('liquidationPrice')}",
                            "",
                            f"🔒 Kill-Switch  : 계정 #{acc.id} 신규 주문 자동 차단",
                            "",
                            "원인 후보:",
                            "  • 사용자가 Binance UI 에서 직접 진입",
                            "  • DB 손상 / 마이그레이션 누락",
                            "  • 시스템 미인지 진입",
                            "",
                            "👉 대시보드 확인 후 거래소 직접 청산 + Kill-Switch 해제 권장.",
                        ]),
                    )
                except Exception as e:
                    logger.error("Orphan exchange position: Telegram 실패: %s", e)
                position_reconcile_total.labels(status="orphan_exchange_position").inc()
                # Sentry 캡처 — orphan 은 거래소-시스템 정합성 깨진 가장 위험한 신호.
                capture_strategy_event(
                    f"Zombie Guardian orphan exchange position: {symbol} {position_side}",
                    level="fatal",
                    symbol=symbol, side=position_side, account_id=acc.id,
                    extras={"exchange_snapshot": snapshot, "amount": str(amt)},
                    tags={"event_type": "ZOMBIE_ORPHAN_EXCHANGE_POSITION"},
                )
            # ═══════════════════════════════════════════════════════
            # 🚨 Fix 221 (2026-08-30): orphan 이 사라졌으면 Kill-Switch **자동 해제**.
            #
            #   실측 2026-08-29: INJUSDT SHORT amt=-3.9 (명목 20~40 USDT) 하나로
            #   17:02 에 계정 전체가 차단됐다. 그 포지션은 곧 사라졌는데
            #   Kill-Switch 는 `cleared_at=None` 인 채 **44분간 그대로 걸려 있었고**,
            #   그동안 모든 신규 진입이 막혔다 (UNIUSDT SHORT 는 정점확인까지
            #   통과해놓고 30초마다 튕겼다). 사장님이 "자동 전략이 하나도 없어"라고
            #   하신 이유가 이것이다.
            #
            #   같은 사고가 세 번째다 (07-21 ACEUSDT / 08-26 CLUSDT / 08-29 INJUSDT).
            #   발동은 자동인데 **해제만 수동**이라 구조적으로 반복될 수밖에 없었다.
            #
            #   ⚠️ 좁게 연다: 이 사이클에서 이 계정의 orphan 이 **0건**이고,
            #      Kill-Switch 가 **바로 그 사유(ORPHAN_EXCHANGE_POSITION)** 로 켜진
            #      경우만. 사장님이 수동으로 켰거나 다른 사유(손실한도 등)면 손대지 않는다.
            # ═══════════════════════════════════════════════════════
            if _orphan_here == 0:
                try:
                    _ks_row = db.execute(
                        select(AccountKillSwitch).where(
                            AccountKillSwitch.exchange_account_id == acc.id
                        )
                    ).scalar_one_or_none()
                    if (
                        _ks_row is not None
                        and _ks_row.is_enabled
                        and str(_ks_row.reason_code or "") == "ZOMBIE:ORPHAN_EXCHANGE_POSITION"
                    ):
                        AccountKillSwitchService(db).clear(acc.id)
                        logger.warning(
                            "[Fix221] 🔓 Kill-Switch 자동 해제 — account #%s: "
                            "orphan 포지션이 더 이상 없음 (원 사유: %s / 발동 %s)",
                            acc.id, _ks_row.reason_message, _ks_row.triggered_at,
                        )
                        db.add(RiskEvent(
                            event_type="KILL_SWITCH_AUTO_CLEARED",
                            severity="WARN",
                            title=f"🔓 Kill-Switch 자동 해제 — account #{acc.id}",
                            message=(
                                "orphan 포지션이 사라져 자동 해제했습니다 (Fix 221). "
                                f"원 사유: {_ks_row.reason_message} / "
                                f"발동 시각: {_ks_row.triggered_at} / "
                                "발동은 자동인데 해제만 수동이라, 먼지 하나로 "
                                "계정 전체가 장시간 멈추는 사고가 세 번 반복됐습니다."
                            ),
                            event_payload={"account_id": acc.id},
                        ))
                        db.commit()
                except Exception as _e221:
                    logger.error("[Fix221] Kill-Switch 자동 해제 실패 acc=%s: %s", acc.id, _e221)
        except Exception as e:
            logger.error("Orphan exchange detect 실패 acc=%s: %s", acc.id, e)
            capture_strategy_event(
                "detect_orphan_exchange_positions failed",
                level="error",
                account_id=acc.id, error=e,
                tags={"event_type": "ORPHAN_DETECT_FAILED"},
            )
    return found


def detect_orphan_exchange_open_orders(
    db: Session,
    *,
    decrypt_func,
    auto_cancel: bool = False,
) -> int:
    """거래소에 open order (LIMIT 미체결) 가 있지만 매칭 active strategy 없음 → WARN.

    사용자 #VICUSDT 사례 (2026-05-15 보고):
    - 2 일 전 (5-13) 발송된 LIMIT order (Open Short 397 VIC, filled 0) 가
      거래소 open orders 에 머물러 있음
    - 매칭 strategy 가 archived/stopped 됐는데 cancel_all_orders 누락된 케이스
    - position 좀비 (detect_orphan_exchange_positions) 와 다름 — 아직 진입 안 됨

    매칭 기준:
    - DB 의 Order row 중 client_order_id 가 같은 active 주문 존재 여부 (정확)
    - 또는 (symbol, side) 의 ACTIVE_LIKE strategy 가 있으면 정상으로 간주

    auto_cancel=False (default): WARN 만 기록 (운영자 판단)
    auto_cancel=True: cancel_all_orders 로 자동 취소 (위험 — 실수로 활성 주문 취소 가능)

    Returns: orphan open order 발견 건수
    """
    from app.integrations.binance.client import BinanceClient
    from app.models.order import Order
    from datetime import datetime, timezone

    accounts = db.execute(
        select(ExchangeAccount).where(ExchangeAccount.is_active.is_(True))
    ).scalars().all()
    found = 0
    for acc in accounts:
        # 2026-05-18 메인넷 전 검토 (사용자 요청): detect_orphan_exchange_positions 와
        # 달리 이 함수는 list_open_orders 를 별도 호출 → ban 윈도우 중에도 무가드 호출
        # → ban 연장 기여 (방금 고친 워커 가드와 동일 클래스 버그). ban 중이면 skip.
        if is_account_banned(acc.id):
            logger.info("detect_orphan_exchange_open_orders: API ban active acc=%s — skip", acc.id)
            continue
        try:
            client = BinanceClient(
                api_key=decrypt_func(acc.api_key_enc),
                api_secret=decrypt_func(acc.api_secret_enc),
                is_testnet=acc.is_testnet,
            )
            open_orders = client.list_open_orders()  # symbol 인자 없음 → 전체
            if not isinstance(open_orders, list):
                continue
            for oo in open_orders:
                client_oid = oo.get("clientOrderId")
                symbol = oo.get("symbol")
                position_side = oo.get("positionSide")
                if not client_oid or not symbol:
                    continue
                # 1) DB 의 Order 에 같은 clientOrderId 가 있고 active strategy 면 정상
                local_order = db.execute(
                    select(Order).where(Order.client_order_id == client_oid).limit(1)
                ).scalar_one_or_none()
                if local_order:
                    # 매칭 strategy 가 active/in-progress 면 정상
                    strat = db.execute(
                        select(StrategyInstance)
                        .where(StrategyInstance.id == local_order.strategy_instance_id)
                        .limit(1)
                    ).scalar_one_or_none()
                    if strat and strat.status in ACTIVE_LIKE and not strat.is_archived:
                        continue  # 정상 활성 주문
                # 2) clientOrderId 매칭 없음 — (symbol, side) 의 active strategy 라도 있는지 fallback 검사
                strat_match = db.execute(
                    select(StrategyInstance)
                    .where(StrategyInstance.exchange_account_id == acc.id)
                    .where(StrategyInstance.symbol == symbol)
                    .where(StrategyInstance.side == position_side)
                    .where(StrategyInstance.status.in_(ACTIVE_LIKE))
                    .where(StrategyInstance.is_archived.is_(False))
                    .limit(1)
                ).scalar_one_or_none()
                if strat_match:
                    continue  # 같은 종목/방향에 active 가 있으면 일단 패스 (broad match)
                # 매칭 없음 — orphan open order!
                found += 1
                order_time_ms = oo.get("time") or oo.get("updateTime")
                age_str = "?"
                if order_time_ms:
                    try:
                        order_time = datetime.fromtimestamp(order_time_ms / 1000, tz=timezone.utc)
                        age_h = (datetime.now(timezone.utc) - order_time).total_seconds() / 3600
                        age_str = f"{age_h:.1f}h"
                    except Exception:
                        pass
                logger.warning(
                    "Orphan open order: %s %s qty=%s price=%s clientOrderId=%s age=%s",
                    symbol, position_side, oo.get("origQty"), oo.get("price"), client_oid, age_str,
                )
                db.add(RiskEvent(
                    strategy_instance_id=None,
                    event_type="ZOMBIE_ORPHAN_OPEN_ORDER",
                    severity="WARN",
                    title=f"⚠️ 거래소 orphan open order — {symbol} {position_side} (age {age_str})",
                    message=(
                        f"거래소에 미체결 LIMIT 주문 있으나 매칭 active strategy 없음. "
                        f"qty={oo.get('origQty')} price={oo.get('price')} clientOrderId={client_oid}. "
                        f"strategy 가 archived/stopped 됐을 때 cancel_all_orders 누락 가능성. "
                        f"거래소에서 직접 취소 권장 (auto_cancel=False)."
                    ),
                    event_payload={
                        "account_id": acc.id,
                        "symbol": symbol,
                        "position_side": position_side,
                        "client_order_id": client_oid,
                        "exchange_order_id": oo.get("orderId"),
                        "orig_qty": str(oo.get("origQty", "")),
                        "price": str(oo.get("price", "")),
                        "age_hours": age_str,
                    },
                ))
                db.commit()
                if auto_cancel:
                    try:
                        client._request("DELETE", "/fapi/v1/order", params={
                            "symbol": symbol, "origClientOrderId": client_oid,
                        }, signed=True)
                        logger.info("Auto-cancelled orphan open order %s %s", symbol, client_oid)
                    except Exception as e:
                        logger.error("Auto-cancel orphan open order 실패: %s", e)
        except Exception as e:
            # rate limit/ban 이면 Redis 마킹 (다음 cycle 자동 skip — ban 연장 차단)
            if maybe_record_ban_from_exc(e, acc.id):
                logger.warning(
                    "detect_orphan_exchange_open_orders: rate limit acc=%s — ban 기록, skip", acc.id
                )
                continue
            logger.error("detect_orphan_exchange_open_orders 실패 acc=%s: %s", acc.id, e)
    return found


def detect_orphan_db_orders(
    db: Session,
    *,
    decrypt_func,
    auto_fix_db: bool = True,
    min_age_seconds: int = 60,
) -> int:
    """DB 의 NEW/PARTIALLY_FILLED order 중 거래소 openOrders 에 없는 것 감지.

    2026-06-02 (#20 fix): 기존 detect_orphan_exchange_open_orders 의 반대 방향.
      - 기존: 거래소에 open 인데 DB 매칭 없음 (orphan 거래소 측)
      - 신규: DB 에 NEW 인데 거래소 openOrders 에 없음 (외부 cancel / expire)

    문제 케이스:
      - 사용자가 Binance UI 에서 직접 LIMIT 주문 취소
      - 거래소가 외부 사유로 expire (시간 초과 등)
      - 우리 DB Order.status 는 NEW 로 stale → stage_trigger 가 매번 같은 stage 재시도
        but 실 주문 없음 → silently 실패 → 다음 단계 진입 불가

    안전 가드:
      - min_age_seconds (default 60) — 최근 생성 order 는 race condition 가능성, skip
      - account 별 list_open_orders 1회 호출 (API 부담 최소)

    auto_fix_db=True: DB Order.status → CANCELED 정정 (다음 stage_trigger 가 재시도 가능)
    auto_fix_db=False: WARN RiskEvent 만 (운영자 판단)

    Returns: 정정/감지한 order 건수
    """
    from datetime import datetime, timezone, timedelta
    from app.integrations.binance.client import BinanceClient
    from app.models.order import Order
    from app.core.api_backoff import is_account_banned, maybe_record_ban_from_exc

    cutoff = datetime.now(timezone.utc) - timedelta(seconds=min_age_seconds)
    accounts = db.execute(
        select(ExchangeAccount).where(ExchangeAccount.is_active.is_(True))
    ).scalars().all()

    fixed = 0
    for acc in accounts:
        if is_account_banned(acc.id):
            logger.info("detect_orphan_db_orders: API ban active acc=%s — skip", acc.id)
            continue

        # 이 계정의 active strategy 들 (archived 제외)
        active_strategy_ids = [
            row[0] for row in db.execute(
                select(StrategyInstance.id)
                .where(StrategyInstance.exchange_account_id == acc.id)
                .where(StrategyInstance.is_archived.is_(False))
            ).all()
        ]
        if not active_strategy_ids:
            continue

        # DB 의 NEW/PARTIALLY_FILLED order (min_age 이상)
        local_orders = db.execute(
            select(Order)
            .where(Order.strategy_instance_id.in_(active_strategy_ids))
            .where(Order.status.in_(["NEW", "PARTIALLY_FILLED"]))
            .where(Order.created_at < cutoff)
        ).scalars().all()
        if not local_orders:
            continue

        # 거래소 openOrders 1회 호출
        try:
            client = BinanceClient(
                api_key=decrypt_func(acc.api_key_enc),
                api_secret=decrypt_func(acc.api_secret_enc),
                is_testnet=acc.is_testnet,
            )
            exchange_open = client.list_open_orders()
        except Exception as e:
            if maybe_record_ban_from_exc(e, acc.id):
                logger.warning("detect_orphan_db_orders: rate limit acc=%s — ban 기록, skip", acc.id)
                continue
            logger.error("detect_orphan_db_orders Binance 호출 실패 acc=%s: %s", acc.id, e)
            continue

        if not isinstance(exchange_open, list):
            continue

        exchange_client_oids = {
            oo.get("clientOrderId") for oo in exchange_open if oo.get("clientOrderId")
        }

        # ══════════════════════════════════════════════════════════════
        # 🚨 Fix 272 (2026-09-01): 「openOrders 에 없음」은 **취소가 아니다.**
        #
        # 실측 사고 (#1930 XPLUSDT):
        #   08:23:20  💉 포지션 추가 MARKET 7,187 발송 -> **즉시 체결**
        #   08:25:43  이 로직이 「openOrders 에 없음」을 보고 **CANCELED 로 정정**
        #   결과: 거래소 실 포지션 28,932 vs DB 체결합 21,745 (차이 = 그 7,187)
        #         평단·total_capital 은 4건을 반영했는데 **주문 이력만 어긋났다**
        #         -> 「포지션 수량 불일치」 알림이 계속 떴고 학습 데이터도 오염됐다
        #
        # 원인: **체결되어 사라진 것**과 **취소되어 사라진 것**을 구별하지 않았다.
        #   - MARKET 은 즉시 체결되므로 openOrders 에 **절대** 안 나타난다 = 항상 거짓 양성
        #   - LIMIT 도 체결되면 사라진다 = 스트림을 놓치면 같은 오판정
        #
        # 수정: 단정하지 말고 **거래소에 그 주문의 실제 상태를 묻는다**(get_order).
        #   FILLED  -> FILLED 로 정정 + 체결 수량·평균가 복구 (회계 수리)
        #   CANCELED/EXPIRED -> CANCELED (원래 의도대로)
        #   조회 실패 -> **건드리지 않는다** (기록을 훼손하느니 그대로 두는 게 낫다)
        #
        # API 비용: 후보 1건당 weight 1. 후보는 「60초 넘게 NEW 로 남은 주문」뿐이라 드물다.
        #   폭주 방지로 사이클당 상한을 둔다.
        # ══════════════════════════════════════════════════════════════
        _probe_budget = 20
        for lo in local_orders:
            if lo.client_order_id in exchange_client_oids:
                continue  # 정상 (양쪽 다 있음)
            old_status = lo.status

            # ── 거래소에 실제 상태를 묻는다 ──
            _real = None
            if _probe_budget > 0 and lo.symbol and lo.client_order_id:
                _probe_budget -= 1
                try:
                    _real = client.get_order(
                        symbol=lo.symbol, orig_client_order_id=lo.client_order_id,
                    )
                except Exception as _qe:
                    logger.warning(
                        "[Fix272] %s 주문 상태 조회 실패 — 기록을 건드리지 않는다: %s",
                        lo.client_order_id, _qe,
                    )
                    continue          # 🚨 모르면 그대로 둔다

            if _real is not None:
                _rs = str(_real.get("status") or "").upper()
                if _rs in ("FILLED", "PARTIALLY_FILLED"):
                    # 체결되어 사라진 것이었다 — 회계를 수리한다
                    try:
                        lo.status = _rs
                        _eq = _real.get("executedQty")
                        _ap = _real.get("avgPrice")
                        if _eq is not None:
                            lo.executed_qty = Decimal(str(_eq))
                        if _ap is not None and Decimal(str(_ap)) > 0:
                            lo.avg_price = Decimal(str(_ap))
                        lo.updated_at = datetime.now(timezone.utc)
                    except Exception as _fe:
                        logger.warning("[Fix272] %s 체결 복구 실패: %s", lo.client_order_id, _fe)
                    logger.warning(
                        "[Fix272] ✅ %s 는 **체결**된 주문이었다 (status=%s qty=%s @ %s) — "
                        "취소로 뒤집지 않고 정정했다. 옛 DB status=%s",
                        lo.client_order_id, _rs, _real.get("executedQty"),
                        _real.get("avgPrice"), old_status,
                    )
                    fixed += 1
                    continue
                if _rs not in ("CANCELED", "EXPIRED", "REJECTED"):
                    # NEW/기타 = 아직 살아 있다 (openOrders 조회와 경쟁했을 수 있다)
                    logger.info(
                        "[Fix272] %s 거래소 status=%s — 취소 아님, 그대로 둔다",
                        lo.client_order_id, _rs,
                    )
                    continue
                # 여기 오면 진짜 취소/만료다 → 아래 기존 경로

            if auto_fix_db:
                lo.status = "CANCELED"
                lo.updated_at = datetime.now(timezone.utc)
            db.add(RiskEvent(
                strategy_instance_id=lo.strategy_instance_id,
                event_type="DB_ORDER_OUT_OF_SYNC",
                severity="WARN",
                title="⚠️ DB 주문이 거래소에 없음 — 외부 cancel 감지",
                message=(
                    f"DB order {lo.client_order_id} (was status={old_status}) 가 "
                    f"거래소 openOrders 에 없음. 외부에서 cancel 됐거나 expire. "
                    + ("DB status → CANCELED 자동 정정." if auto_fix_db else "WARN only.")
                ),
                event_payload={
                    "client_order_id": lo.client_order_id,
                    "old_status": old_status,
                    "new_status": "CANCELED" if auto_fix_db else old_status,
                    "exchange_account_id": acc.id,
                    "auto_fix_db": auto_fix_db,
                },
            ))
            fixed += 1
            logger.info(
                "detect_orphan_db_orders: %s order %s strategy=%s (was %s)",
                "fixed" if auto_fix_db else "warn",
                lo.client_order_id, lo.strategy_instance_id, old_status,
            )

    if fixed > 0:
        db.commit()

    return fixed
