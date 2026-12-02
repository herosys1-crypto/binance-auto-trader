"""자본 단계 점검 판정 함수."""
import importlib.util
from pathlib import Path

P = Path(__file__).resolve().parents[1] / "scripts/pump_flip_stage_check.py"
spec = importlib.util.spec_from_file_location("pfsc", P)
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)

R = lambda side, pnl, cap=100, ref=1.0, avg=1.001: {"side": side, "pnl": pnl, "capital": cap, "entry_ref": ref, "avg_entry": avg}


def test_small_sample_holds():
    assert "표본 부족" in S.judge([R("SHORT", 25)] * 9, 14.7, False)["verdict"]


def test_pass_and_scaling_by_capital():
    rows = [R("SHORT", 125, 500)] * 8 + [R("SHORT", -200, 500), R("LONG", 100, 500)]   # 100 환산 25·−40·20
    out = S.judge(rows, 14.7, False)
    assert out["checks"]["② 최악 1건 한도 안"] and out["verdict"].startswith("다음 단계")


def test_fail_cases():
    base = [R("SHORT", 25)] * 10
    assert S.judge(base, 14.7, True)["checks"]["④ 손실 차단기 없음"] is False
    assert S.judge(base + [R("SHORT", -80)], 14.7, False)["checks"]["② 최악 1건 한도 안"] is False
    assert S.judge([R("SHORT", 25, avg=1.02)] * 10, 14.7, False)["checks"]["③ 체결 밀림 ≤ 0.5%"] is False
    assert S.judge([R("SHORT", 2)] * 10, 14.7, False)["checks"]["① 건당 ≥ 그림자 절반"] is False
