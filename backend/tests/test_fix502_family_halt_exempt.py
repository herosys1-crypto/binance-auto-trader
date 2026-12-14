"""Fix 502 — 자동매매 전면 중단 중 「가족 단독 예외」(급등 정점만) + 인스턴스 설정 우선."""
import ast
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services import auto_trading_halt as H
from app.services import pump_flip_live as L

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def halted(monkeypatch):
    monkeypatch.setattr(H, "FORCE_HALT", True)
    state = {"ok": True}
    monkeypatch.setattr(L, "live_params", lambda db, fam=L.FAM_4H: {"ok": state["ok"], "why": "" if state["ok"] else "모드 on 아님"})
    return state


def test_family_exempt_only_pumpflip_and_only_when_ready(halted):
    assert H.family_exempt(None, "auto_pumpflip") is True
    assert H.family_exempt(None, None) is False and H.family_exempt(None, "auto_pds") is False
    halted["ok"] = False
    assert H.family_exempt(None, "auto_pumpflip") is False


def test_family_exempt_failure_blocks(monkeypatch):
    def boom(db, fam=None):
        raise RuntimeError("db")
    monkeypatch.setattr(L, "live_params", boom)
    assert H.family_exempt(None, "auto_pumpflip") is False


def test_create_gate(halted):
    H.check_create(None, entry_origin="auto_pumpflip", entry_profile=None)          # 통과
    with pytest.raises(ValueError):
        H.check_create(None, entry_origin=None, entry_profile=None)                  # 다른 자동 = 막힘
    halted["ok"] = False
    with pytest.raises(ValueError):
        H.check_create(None, entry_origin="auto_pumpflip", entry_profile=None)       # 준비 안 됨 = 막힘


def test_order_gate(halted):
    si = SimpleNamespace(id=1, symbol="X", entry_origin="auto_pumpflip", entry_signal="pumpflip")
    H.check_order(None, si, action="1단계")                                         # 통과
    with pytest.raises(ValueError):                                                  # 출처만 같고 표식이 다르면 막힘
        H.check_order(None, SimpleNamespace(id=3, symbol="Z", entry_origin="auto_pumpflip", entry_signal="pds"), action="1단계")
    with pytest.raises(ValueError):
        H.check_order(None, si, action="포지션 추가", manual_only=True)              # 사람 버튼 전용은 예외도 막힘
    with pytest.raises(ValueError):
        H.check_order(None, SimpleNamespace(id=2, symbol="Y", entry_origin=None), action="1단계")


def test_loss_breaker_blocks_exempt_family_over_limit(halted, monkeypatch):
    """중단 중에도 예외 가족에는 손실 차단기가 실제로 걸린다: 한도 초과 = 막음 · 미만 = 통과."""
    from app.services import family_loss_breaker as B
    monkeypatch.setattr(B, "FORCE_OFF", None, raising=False)
    monkeypatch.setattr(B, "enabled", lambda db: True)
    monkeypatch.setattr(B, "_trip", lambda *a, **k: None)
    kw = dict(strategy_type="pump_flip", template_name="PUMPFLIP_X", entry_origin="auto_pumpflip", symbol="X", side="SHORT")
    monkeypatch.setattr(B, "state", lambda db, key: {"tripped": False, "pnl": -200.0, "limit": 150.0, "days": 7, "n": 4})
    with pytest.raises(ValueError):
        B.check(None, **kw)
    monkeypatch.setattr(B, "state", lambda db, key: {"tripped": False, "pnl": -50.0, "limit": 150.0, "days": 7, "n": 1})
    assert B.check(None, **kw)["family"] == "pumpflip"


def test_instance_settings_are_never_overwritten():
    """인스턴스 설정 우선(사장님 12/02): 그림자 워커·실주문 모듈은 방금 만든 인스턴스에 처음 한 번만 표식을 넣고, 그 뒤 어떤 인스턴스 설정도 쓰지 않는다."""
    live_src = (ROOT / "app/services/pump_flip_live.py").read_text(encoding="utf-8")
    worker_src = (ROOT / "app/workers/pump_flip_worker.py").read_text(encoding="utf-8")
    tree = ast.parse(live_src)
    setattr_funcs = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
                     and any(isinstance(c, ast.Call) and getattr(c.func, "id", "") == "setattr" for c in ast.walk(n))}
    assert setattr_funcs == {"_tag"}
    callers = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
               and any(isinstance(c, ast.Call) and getattr(c.func, "id", "") == "_tag" for c in ast.walk(n))}
    assert callers == {"open_live"}
    for key in ("tp1_pct_override", "force_sl_roi_override", "trailing_retrace_pct", "force_sl_enabled_override"):
        assert key not in worker_src


# ─── 속성 (Hypothesis) — 중단 게이트 조합 ───
hyp = pytest.importorskip("hypothesis")
from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

ORIGINS = st.one_of(st.none(), st.sampled_from(["auto_pumpflip", "manual_modal", "auto_pds", "", "AUTO_PUMPFLIP"]), st.text(max_size=8))
SIGNALS = st.one_of(st.none(), st.sampled_from(["pumpflip", "pds", ""]), st.text(max_size=6))


@settings(max_examples=400, deadline=None)
@given(ORIGINS, SIGNALS, st.booleans(), st.booleans(), st.booleans())
def test_p_gate_invariants(origin, signal, ready, manual_only, manual_action):
    """중단 중: 통과 ⟺ 사람 버튼 ∨ (¬사람 전용 ∧ (사람 모달 전략 ∨ (출처=auto_pumpflip ∧ 표식=pumpflip ∧ 준비됨)))."""
    prev_halt = H.FORCE_HALT
    H.FORCE_HALT = True
    orig = L.live_params
    L.live_params = lambda db, fam=L.FAM_4H: {"ok": ready}
    try:
        si = SimpleNamespace(id=1, symbol="X", entry_origin=origin, entry_signal=signal)
        try:
            H.check_order(None, si, action="t", manual_action=manual_action, manual_only=manual_only)
            passed = True
        except ValueError:
            passed = False
    finally:
        L.live_params = orig
        H.FORCE_HALT = prev_halt          # conftest 값으로 되돌림
    want = manual_action or (not manual_only and (origin == "manual_modal" or (origin == "auto_pumpflip" and signal == "pumpflip" and ready)))
    assert passed == want


def test_chart_gate_screen_default_matches_engine():
    """관제실 「차트 자리 게이트」 기본 표시 = 엔진 판정(mode_for) 가족 기본 (12/02 화면에 「적용」으로 보이던 오류)."""
    from app.services import auto_control as AC
    from app.services.chart_gate_live import FAMILY_DEFAULT
    seen = [c for p in AC.panels() for c in p.ctls if p.fam in FAMILY_DEFAULT and c.key == f"{p.fam}_chart_gate"]
    assert seen and all(c.default == FAMILY_DEFAULT[c.key[:-len("_chart_gate")]] for c in seen)


def test_control_state_marks_exempt_family(halted, monkeypatch):
    """관제실 줄 표시: 중단 중 예외 가족은 halt_exempt=True (화면 「ON·중단 예외」)."""
    src = (ROOT / "app/services/auto_control_state.py").read_text(encoding="utf-8")
    assert '"halt_exempt"' in src and "family_exempt(db, o)" in src
    assert {o.removeprefix("auto_") for o in H.FAMILY_EXEMPT_ORIGINS if H.family_exempt(None, o)} == {"pumpflip", "pumpflip4hx", "pumpflipi4"}   # Fix 544 i4 · Fix 526: 가짜 준비 = 두 가족 모두
    js = (ROOT / "app/static/js/auto-control.js").read_text(encoding="utf-8")
    assert "p.halt_exempt" in js and "ON·중단 예외" in js
