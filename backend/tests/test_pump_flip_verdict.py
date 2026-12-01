"""사전등록 12/15 그림자 판정 함수 시험."""
import importlib.util
from pathlib import Path

P = Path(__file__).resolve().parents[1] / "scripts/entry_condition_study/pump_flip_verdict_2026_12_15.py"
spec = importlib.util.spec_from_file_location("pfv", P)
V = importlib.util.module_from_spec(spec)
spec.loader.exec_module(V)


def test_too_few_is_extend():
    out = V.summarize([("SHORT", "CLOSED", 24.8, "익절")] * 7 + [("LONG", "OPEN", None, None)])
    assert out["verdict"] == "연장" and out["open"] == 1 and out["closed"] == 7


def test_pass_when_near_research():
    rows = [("SHORT", "CLOSED", 24.8, "익절")] * 6 + [("SHORT", "CLOSED", -40.2, "손절")] + [("LONG", "CLOSED", 49.8, "익절")] * 2 \
        + [("LONG", "CLOSED", -30.2, "손절")]
    out = V.summarize(rows)
    assert out["checks"]["P2 SHORT 건당 ≥ +7.35"] and out["checks"]["P3 LONG 건당 ≥ +4.9"]
    assert out["verdict"] == "실주문 설계 진행"


def test_gap_loss_fails_floor_and_bad_values_skipped():
    rows = [("SHORT", "CLOSED", 24.8, "익절")] * 8 + [("SHORT", "CLOSED", -80.2, "손절"), ("SHORT", "CLOSED", "nan", "익절"),
                                                    ("X", "CLOSED", 10, "?")]
    out = V.summarize(rows)
    assert out["closed"] == 9 and out["checks"]["P4 최악 한 건"] is False and out["verdict"] == "기각 또는 수정"


def test_side_sample_rules():
    rows = [("SHORT", "CLOSED", 24.8, "익절")] * 8 + [("LONG", "CLOSED", -30.2, "손절")] * 2
    out = V.summarize(rows)
    assert "P3 LONG 건당 ≥ +4.9" not in out["checks"]        # LONG 3건 미만은 판정 안 함
    assert out["verdict"] == "실주문 설계 진행"
