"""Fix 499 — 기존 로직 감추기 (지우지 않고 기본 감춤)."""
import re
from pathlib import Path

from app.services import legacy_logic as LG

ROOT = Path(__file__).resolve().parents[1]
MANUAL_OR_INFRA = {"auto_reentry", "success_pyramiding", "ladder_restart", "managed_symbols", "scheduled_entry",
                   "ichikijun_exit", "ichikijun_board", "stage_trigger", "pump_profile", "emapb_watch", "tp_sl",
                   "position_reconcile", "paper_trading", "pump_flip", "listenkey_keepalive", "daily_loss_check",
                   "liquidation_risk", "martingale_gate_validator"}


def _registered_ids() -> set[str]:
    src = (ROOT / "app/workers/scheduler_runner.py").read_text(encoding="utf-8")
    return set(re.findall(r'id="([a-z0-9_]+)"', src))


def test_legacy_jobs_exist_and_spare_manual_and_infra():
    ids = _registered_ids()
    assert LG.LEGACY_JOBS | LG.LEGACY_JOBS_AFTER_VERDICT <= ids
    assert not ((LG.LEGACY_JOBS | LG.LEGACY_JOBS_AFTER_VERDICT) & MANUAL_OR_INFRA)


def test_should_skip_default_hidden_and_switch():
    now = LG.VERDICT_DONE_MS - 1
    assert LG.should_skip("rule_families", now, visible=False)
    assert not LG.should_skip("rule_families", now, visible=True)
    assert not LG.should_skip("pump_flip", now, visible=False)
    assert not LG.should_skip("auto_reentry", now, visible=False)
    # 판정 남은 분석 잡은 12/16 UTC 부터 감춤
    assert not LG.should_skip("strategy_council", now, visible=False)
    assert LG.should_skip("strategy_council", LG.VERDICT_DONE_MS, visible=False)


def test_read_failure_means_hidden(monkeypatch):
    def boom():
        raise RuntimeError("db down")
    monkeypatch.setattr(LG, "_read_visible", boom)
    LG._CACHE.update(t=0.0, v=True)
    assert LG.is_visible(now=10_000.0) is False


def test_control_room_switch_default_hidden():
    from app.services import auto_control as AC
    c = {x.key: x for x in AC.global_ctls()}["legacy_logic_visible"]
    assert c.kind == "switch" and c.default == "0" and c.off_means == "0"


def test_office_board_shows_hidden_as_off():
    from app.services import office_board as OB
    st, rec = OB.job_status({"rule_families": {"s": 100.0, "st": "hidden"}}, ("rule_families",), 60, 200.0)
    assert st == "off"


def test_index_cards_marked_and_manual_cards_untouched():
    html = (ROOT / "app/static/index.html").read_text(encoding="utf-8")
    for cid in ("live-pump-dump-card", "strategy-suggestions-card", "learn-analyze-combined-card", "strategy-council-card",
                "ichikijun-lab-card", "pump-bb-alerts-card", "reentry-alerts-card", "unified-15m-monitoring-card"):
        assert f'id="{cid}" data-legacy="1"' in html
    for cid in ("live-status-card", "ema-pullback-card", "managed-symbols-card"):
        assert f'id="{cid}" data-legacy' not in html
    assert "body:not(.legacy-on) [data-legacy]{display:none !important}" in html
    assert "/static/js/legacy-toggle.js" in html


# ─── 속성 (Hypothesis) ───
import pytest  # noqa: E402
hyp = pytest.importorskip("hypothesis")
from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

JOBS = sorted(LG.LEGACY_JOBS | LG.LEGACY_JOBS_AFTER_VERDICT | MANUAL_OR_INFRA)


@settings(max_examples=300, deadline=None)
@given(st.one_of(st.sampled_from(JOBS), st.text(max_size=20)), st.integers(min_value=0, max_value=2 * LG.VERDICT_DONE_MS),
       st.booleans())
def test_p1_skip_iff_hidden_and_listed(job, now_ms, visible):
    """건너뜀 ⟺ (감춤 목록에 있음) ∧ (보이기 꺼짐). 사람 인스턴스·인프라 잡은 어떤 경우에도 건너뛰지 않는다."""
    got = LG.should_skip(job, now_ms, visible=visible)
    assert got == ((job in LG.hidden_jobs(now_ms)) and not visible)
    if job in MANUAL_OR_INFRA:
        assert got is False


@settings(max_examples=300, deadline=None)
@given(st.one_of(st.none(), st.text(max_size=12), st.integers(), st.floats(allow_nan=True),
                 st.sampled_from(["1", "true", "on", "yes", "0", "nan", " 1 ", "TRUE", "On"])))
def test_p2_only_explicit_truthy_shows(raw):
    """명시적 참만 보임 — 나머지는 감춤(fail-closed)."""
    want = isinstance(raw, (str, int)) and not isinstance(raw, bool) and str(raw).strip().lower() in ("1", "true", "on", "yes")
    assert LG.parse_visible(raw) == want


def test_fix505_control_room_marks_hidden_legacy(monkeypatch):
    """관제실 줄: 감춘 기존 로직 잡은 legacy_hidden=True · 새 전략(pump_flip)은 False · 보이기 켜면 전부 False."""
    from app.services import auto_control_state as S
    monkeypatch.setattr(S, "_rows", lambda db, keys: {})
    monkeypatch.setattr(S, "_family_counts", lambda db: ({}, {}, None))
    monkeypatch.setattr(S, "_shadow_counts", lambda: {})
    monkeypatch.setattr(S, "_kill_switches", lambda db: [])
    monkeypatch.setattr(LG, "is_visible", lambda now=None: False)
    ov = S.build(None)
    by = {p["id"]: p for p in ov["panels"]}
    assert by["pumpflip"]["legacy_hidden"] is False
    assert any(p["legacy_hidden"] for p in ov["panels"] if p["job"] in LG.LEGACY_JOBS)
    monkeypatch.setattr(LG, "is_visible", lambda now=None: True)
    assert not any(p["legacy_hidden"] for p in S.build(None)["panels"])
