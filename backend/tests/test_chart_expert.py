"""chart_expert 도구 — 지표 계산과 단계 구분."""
import importlib.util
import math
from pathlib import Path

import pytest

_p = Path(__file__).resolve().parents[1] / "scripts" / "chart_expert.py"
_s = importlib.util.spec_from_file_location("chart_expert", _p)
ce = importlib.util.module_from_spec(_s)
_s.loader.exec_module(ce)


def bars(cs, vol=10.0):
    return [[i, c, c * 1.01, c * 0.99, c, vol] for i, c in enumerate(cs)]


def test_short_history_is_none():
    assert ce.measure(bars([1.0] * 59)) is None


def test_flat_market_is_neutral():
    x = ce.measure(bars([5.0] * 80))
    assert x["hist"] == pytest.approx(0) and x["bb_pos"] == 50 and x["rsi6"] == 50 and x["obv_pos"] == 50


def test_uptrend_and_downtrend_are_opposite():
    up = ce.measure(bars([1.01**i for i in range(120)]))
    dn = ce.measure(bars([1.01**-i for i in range(120)]))
    assert up["fast"] > 0 > dn["fast"] and up["rsi6"] == 100 and dn["rsi6"] == 0
    assert up["obv_pos"] == 100 and dn["obv_pos"] == 0 and up["bb_pos"] > 50 > dn["bb_pos"]
    assert up["new_high"] and dn["new_low"]


def test_macd_matches_reference():
    cs = [10 + math.sin(i / 5) + i * 0.01 for i in range(100)]
    def ref(xs, n):
        y = xs[0]
        r = [y]
        for v in xs[1:]:
            y = y + (v - y) * 2 / (n + 1)
            r.append(y)
        return r
    f = [a - b for a, b in zip(ref(cs, 12), ref(cs, 26))]
    x = ce.measure(bars(cs))
    assert x["hist"] == pytest.approx(f[-1] - ref(f, 9)[-1])


def test_bar_word_and_obv_drop():
    assert ce.bar_word(1, True) == "양수 커지는 중" and ce.bar_word(1, False) == "양수 줄어드는 중"
    assert ce.bar_word(-1, False) == "음수 커지는 중" and ce.bar_word(-1, True) == "음수 줄어드는 중"
    x = ce.measure(bars([1.0 + 0.01 * i for i in range(81)] + [1.8 - 0.01 * i for i in range(1, 21)]))
    assert x["obv_drop"] == pytest.approx(25) and ce.measure(bars([1.01**-i for i in range(80)]))["obv_drop"] == 0


@pytest.mark.parametrize("m,t", [(2.99, "단계 아님"), (3, "일반"), (9.99, "일반"), (10, "극단"), (20, "초극단")])
def test_tier(m, t):
    assert ce.tier(m).startswith(t)


def test_bad_symbol_does_not_call_network(monkeypatch):
    monkeypatch.setattr(ce, "fetch", lambda *a, **k: pytest.fail("network"))
    assert ce.main(["x", "A&b=1"]) == 2
