"""위험 사건 종류별 조치 분류 (Fix 591, 2026-12-22 사장님 「넣어줘」).

배경:
- 하트비트·일일 보고·상태판이 저장된 등급(CRITICAL/ERROR)으로 「주의 필요」를 셌다.
- 운영 DB 30일: 720시간 중 632시간(88%)에 CRITICAL 이 있었지만, 사람이 실제로
  손대야 하는 사건이 있던 시간은 51시간(7%)뿐이었다. 청산 위험 경보(LIQUIDATION_RISK_ALERT)
  하나가 CRITICAL 을 독차지해 진짜 사고가 묻혔다.
- 그래서 종류 코드마다 「무엇을 해야 하는가」를 한 번 정해 두고, 세 곳은 이 표의
  「사람 조치」만 센다. 저장된 등급(severity)과 텔레그램 개별 알림은 그대로 둔다.

분류 (근거 표: ai_hq 02_Output/Duel_Lab/jev-binance-errorlog/위험사건_종류별_조치분류표_2026-12-22.xlsx):
- HUMAN     사람 조치 — 사람이 입금·정리·확인해야 풀림, 또는 거래소 반영 여부를 모름
- WARN      경고     — 위험이 커지는 중이지만 봇이 계속 다루는 중
- AUTO      자동 처리 — 봇이 계획대로 처리함(손절 발동 등)
- INFO      정보     — 설정 변경·수동 조작 기록
- TRANSIENT 일시 오류 — 스트림 키 만료·갱신처럼 저절로 풀림

불변식:
1. 표에 없는 종류는 항상 HUMAN (새 사고 종류가 조용히 묻히지 않게).
2. 결과는 다섯 값 중 하나다.
3. 같은 (종류, 등급) 은 언제나 같은 결과다(DB·시간·설정을 읽지 않는다).
"""
from __future__ import annotations

from typing import Final

HUMAN: Final = "HUMAN"
WARN: Final = "WARN"
AUTO: Final = "AUTO"
INFO: Final = "INFO"
TRANSIENT: Final = "TRANSIENT"

ALL_CLASSES: Final = (HUMAN, WARN, AUTO, INFO, TRANSIENT)

CLASS_LABEL_KO: Final = {
    HUMAN: "사람 조치",
    WARN: "경고",
    AUTO: "자동 처리",
    INFO: "정보",
    TRANSIENT: "일시 오류",
}

# 등급에 따라 갈리는 종류 — TP 청산 감사: CRITICAL/ERROR→사람 조치, WARN→경고, 그 밖→자동 처리
_BY_SEVERITY: Final = frozenset({"TP_EXECUTION_AUDIT"})

EVENT_ACTION_CLASS: Final[dict[str, str]] = {
    # ---- HUMAN ----
    "ADD_MARGIN_FAILED": HUMAN,
    "ARCHIVE_WITH_NONZERO_POSITION": HUMAN,
    "COPY_CHILD_STUCK": HUMAN,
    "EDIT_MODE_CUMULATIVE_LOGIC_VIOLATION": HUMAN,
    "EMERGENCY_CLOSE_PLACE_FAILED": HUMAN,
    "EMERGENCY_CLOSE_VERIFY_FAILED": HUMAN,
    "ENTRY_FAILED_RESIDUE_KEPT": HUMAN,
    "ENTRY_VERIFY_FAILED": HUMAN,
    "MARTINGALE_GATE_MISSING": HUMAN,
    "PARTIAL_CLOSE_VERIFY_FAILED": HUMAN,
    "PREFLIGHT_BLOCKED": HUMAN,
    "SELF_CHECK_MISMATCH": HUMAN,
    "SETTING_PRESERVATION_AUTO_ENTRY_MISSED": HUMAN,
    "SILENT_BUG_LIQ_PRICE_NULL": HUMAN,
    "SILENT_BUG_POS_QTY_MISMATCH": HUMAN,
    "SILENT_BUG_V206_ENTRY_SNAPSHOT_MISSING": HUMAN,
    "STAGE_CALC_AUDIT_VIOLATION": HUMAN,
    "STOPPING_STUCK_DETECTED": HUMAN,
    "TP_MISS_DETECTED": HUMAN,
    "ZOMBIE_GUARDIAN_FORCE_STOP": HUMAN,
    "ZOMBIE_ORPHAN_EXCHANGE_POSITION": HUMAN,
    # ---- WARN ----
    "COPY_ORDER_FAILED": WARN,
    "CRISIS_MODE_TRIGGERED": WARN,
    "DB_ORDER_OUT_OF_SYNC": WARN,
    "EMERGENCY_CLOSE_LIMIT_FALLBACK": WARN,
    "EMERGENCY_CLOSE_RETRY_ATTEMPTED": WARN,
    "EXIT_FULL_CLOSE_MISMATCH": WARN,
    "EXIT_FULL_CLOSE_UNVERIFIED": WARN,
    "LIQUIDATION_RISK_ALERT": WARN,
    "LOSS_THRESHOLD_50PCT_REACHED": WARN,
    "POSITION_QTY_MISMATCH": WARN,
    "POSITION_RECONCILE_ERROR": WARN,
    "POSITION_RECONCILE_MISS": WARN,
    "RECONCILE_HALT_DEFER": WARN,
    "SL_PROGRESS_80PCT_REACHED": WARN,
    "STAGE_ADDITIONAL_MARGIN_FAILED": WARN,
    "ZOMBIE_ORPHAN_DUST_OR_ACKED": WARN,
    "ZOMBIE_ORPHAN_OPEN_ORDER": WARN,
    "ZOMBIE_ORPHAN_RACE_DEFERRED": WARN,
    # ---- AUTO ----
    "ADD_MARGIN_SUCCESS": AUTO,
    "COPY_RETRY": AUTO,
    "COPY_VERIFIED": AUTO,
    "EMERGENCY_CLOSE_RETRY_SUCCEEDED": AUTO,
    "EXTERNAL_CLOSE_PNL_RECORDED": AUTO,
    "FORCE_SL_FULL_CLOSE": AUTO,
    "FORCE_SL_PARTIAL_TRIM": AUTO,
    "FORCE_SL_RESIDUE_KEPT": AUTO,
    "FORCE_STOP_LOSS_TRIGGERED": AUTO,
    "KILL_SWITCH_AUTO_CLEARED": AUTO,
    "MANUAL_TP_PROTECT_APPLIED": AUTO,
    "RECONCILE_AUTO_STOP_ORPHAN": AUTO,
    "RECONCILE_FLAT_POSITION_CLEANUP": AUTO,
    "RECONCILE_RECOVERED_PENDING": AUTO,
    "RECONCILE_STOPPING_ZOMBIE_CLEANUP": AUTO,
    "RECONCILE_TRIGGER_RECOVERED": AUTO,
    "SETTING_PRESERVATION_AUTO_ENTRY_BLOCKED": AUTO,
    "STOP_FAST_FINALIZE": AUTO,
    "STOP_LOSS_TRIGGERED": AUTO,
    "TOTAL_CAPITAL_AUTO_SYNC": AUTO,
    "TP_MIN_STEP_ENFORCED": AUTO,
    "ZOMBIE_DUPLICATE_ACTIVE_DEMOTED": AUTO,
    "ZOMBIE_TERMINAL_QTY_RESET": AUTO,
    # ---- INFO ----
    "ACCOUNT_UPDATE": INFO,
    "ADD_POSITION_PRESERVE": INFO,
    "ADD_POSITION_TP_RESET": INFO,
    "COPY_MODE_CHANGED": INFO,
    "COPY_SETTINGS_CHANGED": INFO,
    "FORCE_SL_OVERRIDE_UPDATED": INFO,
    "FORCE_SL_SETTING_CHANGED": INFO,
    "MANUAL_CLEANUP_ACKNOWLEDGED": INFO,
    "MANUAL_RESTORE_AFTER_CONTRACT_CHANGE": INFO,
    "MANUAL_TP": INFO,
    "MANUAL_TP1_OVERRIDE": INFO,
    "OPEN_ORDER_CANCELED_MANUAL": INFO,
    "ORDER_TRADE_UPDATE": INFO,
    "PEAK_BYPASS_CHANGED": INFO,
    "REENTRY_READY": INFO,
    "TP1_THRESHOLD_UPDATED": INFO,
    "TRAILING_RETRACE_UPDATED": INFO,
    "UNTRIGGERED_STAGES_ADDED": INFO,
    "UNTRIGGERED_STAGES_RECALC": INFO,
    "ZOMBIE_ORPHAN_ACKED": INFO,
    # ---- TRANSIENT ----
    "LISTEN_KEY_EXPIRED": TRANSIENT,
    "LISTEN_KEY_RENEWED": TRANSIENT,
    "listenKeyExpired": TRANSIENT,
    "listenKeyRenewed": TRANSIENT,
}


def classify_event(event_type: str | None, severity: str | None = None) -> str:
    """(종류, 저장 등급) → 조치 분류. 모르는 종류는 HUMAN."""
    et = event_type or ""  # 공백 붙은 값도 표에 없는 종류로 본다(= 사람 조치, 안전한 쪽)
    if et in _BY_SEVERITY:
        sev = (severity or "").strip().upper()
        if sev in ("CRITICAL", "ERROR"):
            return HUMAN
        if sev in ("WARN", "WARNING"):
            return WARN
        return AUTO
    return EVENT_ACTION_CLASS.get(et, HUMAN)


def more_urgent(a: str | None, b: str) -> str:
    """두 분류 중 더 급한 쪽 (HUMAN > WARN > AUTO > INFO > TRANSIENT). a 가 None 이면 b.

    같은 종류가 등급에 따라 갈릴 때(TP 청산 감사) 화면의 대표 표식이 사건 순서에 따라
    바뀌지 않게 한다 — 덮어쓰기가 아니라 최댓값.
    """
    if a is None:
        return b
    return a if ALL_CLASSES.index(a) <= ALL_CLASSES.index(b) else b


def needs_human(event_type: str | None, severity: str | None = None) -> bool:
    """사람이 손대야 하는 사건인가 — 하트비트·일일 보고·상태판이 「주의 필요」로 세는 기준."""
    return classify_event(event_type, severity) == HUMAN


__all__ = [
    "HUMAN", "WARN", "AUTO", "INFO", "TRANSIENT", "ALL_CLASSES", "CLASS_LABEL_KO",
    "EVENT_ACTION_CLASS", "classify_event", "more_urgent", "needs_human",
]
