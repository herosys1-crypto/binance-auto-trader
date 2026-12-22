"""Fix 591 — 위험 사건 종류별 조치 분류표 (단위·속성·코드 대조).

불변식:
1. 표에 없는 종류는 항상 HUMAN.
2. 결과는 ALL_CLASSES 다섯 값 중 하나.
3. 같은 (종류, 등급) → 같은 결과.
"""
from __future__ import annotations

import pathlib
import re

from hypothesis import example, given, strategies as st

from app.services.risk_event_action_class import (
    ALL_CLASSES, AUTO, EVENT_ACTION_CLASS, HUMAN, INFO, TRANSIENT, WARN,
    classify_event, more_urgent, needs_human,
)

# 2026-12-22 사장님께 보고한 표의 「사람 조치」 21종 — 바뀌면 표와 보고를 같이 고쳐야 한다.
HUMAN_21 = {
    "ADD_MARGIN_FAILED", "ARCHIVE_WITH_NONZERO_POSITION", "COPY_CHILD_STUCK",
    "EDIT_MODE_CUMULATIVE_LOGIC_VIOLATION", "EMERGENCY_CLOSE_PLACE_FAILED",
    "EMERGENCY_CLOSE_VERIFY_FAILED", "ENTRY_FAILED_RESIDUE_KEPT", "ENTRY_VERIFY_FAILED",
    "MARTINGALE_GATE_MISSING", "PARTIAL_CLOSE_VERIFY_FAILED", "PREFLIGHT_BLOCKED",
    "SELF_CHECK_MISMATCH", "SETTING_PRESERVATION_AUTO_ENTRY_MISSED", "SILENT_BUG_LIQ_PRICE_NULL",
    "SILENT_BUG_POS_QTY_MISMATCH", "SILENT_BUG_V206_ENTRY_SNAPSHOT_MISSING",
    "STAGE_CALC_AUDIT_VIOLATION", "STOPPING_STUCK_DETECTED", "TP_MISS_DETECTED",
    "ZOMBIE_GUARDIAN_FORCE_STOP", "ZOMBIE_ORPHAN_EXCHANGE_POSITION",
}

SEVERITIES = st.sampled_from(["CRITICAL", "ERROR", "WARN", "WARNING", "INFO", "", None, "critical"])


def test_table_counts_match_report():
    from collections import Counter
    c = Counter(EVENT_ACTION_CLASS.values())
    assert c == {HUMAN: 21, WARN: 18, AUTO: 23, INFO: 20, TRANSIENT: 4}
    assert {k for k, v in EVENT_ACTION_CLASS.items() if v == HUMAN} == HUMAN_21


def test_all_values_valid():
    assert set(EVENT_ACTION_CLASS.values()) <= set(ALL_CLASSES)


def test_key_decisions():
    # 청산 위험·손절 80% 임박 = 경고 (하트비트를 독차지하던 두 경보)
    assert classify_event("LIQUIDATION_RISK_ALERT", "CRITICAL") == WARN
    assert classify_event("SL_PROGRESS_80PCT_REACHED", "CRITICAL") == WARN
    # 계획대로 손절 = 자동 처리
    assert classify_event("STOP_LOSS_TRIGGERED", "CRITICAL") == AUTO
    assert classify_event("FORCE_STOP_LOSS_TRIGGERED", "CRITICAL") == AUTO
    # 저장 등급이 WARN 이어도 사람 조치
    assert needs_human("PREFLIGHT_BLOCKED", "WARN")
    assert needs_human("STOPPING_STUCK_DETECTED", "WARN")
    # 옛 정상 목록 5종은 계속 사람 조치가 아님
    for et in ("ORDER_TRADE_UPDATE", "ZOMBIE_ORPHAN_RACE_DEFERRED", "RECONCILE_RECOVERED_PENDING",
               "RECONCILE_AUTO_STOP_ORPHAN", "RECONCILE_STOPPING_ZOMBIE_CLEANUP"):
        assert not needs_human(et, "ERROR"), et


def test_tp_execution_audit_by_severity():
    assert classify_event("TP_EXECUTION_AUDIT", "CRITICAL") == HUMAN
    assert classify_event("TP_EXECUTION_AUDIT", "ERROR") == HUMAN
    assert classify_event("TP_EXECUTION_AUDIT", "critical") == HUMAN
    assert classify_event("TP_EXECUTION_AUDIT", "WARN") == WARN
    assert classify_event("TP_EXECUTION_AUDIT", "INFO") == AUTO
    assert classify_event("TP_EXECUTION_AUDIT", None) == AUTO


@given(st.text(max_size=40), SEVERITIES)
@example("", None)
@example(None, "INFO")
@example("tp_execution_audit", "CRITICAL")
@example("ZOMBIE_FORCE_STOP_ESCALATION", "CRITICAL")
@example("SILENT_BUG_SOMETHING_NEW", "INFO")
@example(" LIQUIDATION_RISK_ALERT ", "CRITICAL")
def test_unknown_types_are_human(et, sev):
    if et is not None and et in EVENT_ACTION_CLASS or et == "TP_EXECUTION_AUDIT":
        return
    assert classify_event(et, sev) == HUMAN
    assert needs_human(et, sev)


@given(st.sampled_from(sorted(EVENT_ACTION_CLASS) + ["TP_EXECUTION_AUDIT", "X_NEW"]), SEVERITIES)
def test_result_valid_and_deterministic(et, sev):
    r = classify_event(et, sev)
    assert r in ALL_CLASSES
    assert classify_event(et, sev) == r
    assert needs_human(et, sev) == (r == HUMAN)


def test_known_type_ignores_severity():
    for et, cls in EVENT_ACTION_CLASS.items():
        for sev in ("CRITICAL", "ERROR", "WARN", "INFO", None):
            assert classify_event(et, sev) == cls, (et, sev)


# 코드에 새 종류가 생기면 분류를 정하게 한다(안 정해도 사람 조치로 세지만, 표를 최신으로 유지).
_DYNAMIC_PREFIXES = ("EDIT_MODE_{", "USER_INTENT_{", "SILENT_BUG_{", "SETTING_PRESERVATION_{")


def test_every_literal_event_type_in_code_is_classified():
    app_dir = pathlib.Path(__file__).resolve().parents[1] / "app"
    pat = re.compile(r'event_type\s*=\s*f?["\']([A-Za-z_][A-Za-z0-9_{}\[\]\'"]*)["\']')
    missing = {}
    seen = 0
    assert app_dir.is_dir(), app_dir
    for p in app_dir.rglob("*.py"):
        for m in pat.finditer(p.read_text(encoding="utf-8", errors="ignore")):
            name = m.group(1)
            seen += 1
            if name.startswith(_DYNAMIC_PREFIXES):
                continue
            if name in EVENT_ACTION_CLASS or name == "TP_EXECUTION_AUDIT":
                continue
            missing.setdefault(name, str(p.relative_to(app_dir)))
    assert seen >= 50, f"코드에서 사건 종류를 {seen}개만 찾음 — 검사 경로가 틀렸을 수 있음"
    assert not missing, (
        f"분류표에 없는 사건 종류: {missing} — app/services/risk_event_action_class.py 에 분류를 추가하세요"
    )


def test_no_code_still_uses_old_benign_list():
    """옛 _BENIGN_EVENT_TYPES 를 지운 뒤 남은 참조(NameError)가 없어야 한다 — scripts/health_check.py --now 포함."""
    root = pathlib.Path(__file__).resolve().parents[1]
    hits = []
    for d in ("app", "scripts"):
        for p in (root / d).rglob("*.py"):
            for i, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                code = line.split("#", 1)[0]
                if "_BENIGN_EVENT_TYPES" in code:
                    hits.append(f"{p.relative_to(root)}:{i}")
    assert not hits, hits


def test_banner_uses_uncapped_human_count():
    js = (pathlib.Path(__file__).resolve().parents[1] / "app" / "static" / "js" / "system-banner.js").read_text(encoding="utf-8")
    assert "human_action_count" in js
    assert "const currentCount = humanTotal" in js


@given(st.lists(st.sampled_from(["CRITICAL", "ERROR", "WARN", "WARNING", "INFO", None, "warn", "critical"]), min_size=1, max_size=8), st.randoms())
def test_representative_class_is_order_independent(sevs, rnd):
    """TP 청산 감사 여러 건의 대표 분류 = 가장 급한 것, 순서와 무관."""
    def rep(seq):
        r = None
        for s in seq:
            r = more_urgent(r, classify_event("TP_EXECUTION_AUDIT", s))
        return r
    shuffled = list(sevs)
    rnd.shuffle(shuffled)
    assert rep(sevs) == rep(shuffled)
    assert rep(sevs) == min((classify_event("TP_EXECUTION_AUDIT", s) for s in sevs), key=ALL_CLASSES.index)


@given(st.text(max_size=20), SEVERITIES)
def test_tp_audit_rule_total(sev_text, sev):
    for s in (sev_text, sev):
        r = classify_event("TP_EXECUTION_AUDIT", s)
        norm = (s or "").strip().upper()
        if norm in ("CRITICAL", "ERROR"):
            assert r == HUMAN
        elif norm in ("WARN", "WARNING"):
            assert r == WARN
        else:
            assert r == AUTO


@given(st.sampled_from(sorted(EVENT_ACTION_CLASS)))
def test_case_variants_are_unknown(et):
    # 종류 코드는 정확히 일치해야 한다 — 소문자 변형은 모르는 종류(사람 조치). (listenKey* 는 원래 소문자라 제외)
    low = et.lower()
    if low in EVENT_ACTION_CLASS:
        return
    assert classify_event(low, "INFO") == HUMAN
