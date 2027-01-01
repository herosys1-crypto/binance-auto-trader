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


CS = ce.chart_shapes


def ohlc(cs):
    return cs, [c * 1.001 for c in cs], [c * 0.999 for c in cs], cs


def zig(top, bottom, n=50):
    """5봉마다 위·아래 선을 번갈아 찍는 종가."""
    return [top(i) if i // 5 % 2 else bottom(i) for i in range(n)]


@pytest.mark.parametrize("top,bottom,name", [
    (lambda i: 110, lambda i: 100, "박스"), (lambda i: 110, lambda i: 100 + .15 * i, "상승 삼각형"), (lambda i: 110 - .15 * i, lambda i: 100, "하락 삼각형"),
    (lambda i: 110 - .08 * i, lambda i: 100 + .08 * i, "대칭 삼각형"), (lambda i: 110 + .3 * i, lambda i: 100 + .3 * i, "상승 채널"), (lambda i: 110 - .3 * i, lambda i: 100 - .3 * i, "하락 채널"),
    (lambda i: 110 + .2 * i, lambda i: 100 + .33 * i, "상승 쐐기"), (lambda i: 105 + .1 * i, lambda i: 100 - .1 * i, "벌어지는 모양")])
def test_textbook_shapes(top, bottom, name):
    y = zig(top, bottom)
    mid = (y[-1] + bottom(49)) / 2
    assert CS.channel(y + [mid])[0] == name
    up, dn = CS.read(*ohlc(y + [top(50) * 1.05])), CS.read(*ohlc(y + [bottom(50) * .95]))
    assert (name + " 위로 깸", 1) in up["signals"] and (name + " 아래로 깸", -1) in dn["signals"]


def test_trendline_keeps_all_closes_on_one_side_and_scales():
    y = [100 + 5 * math.sin(i / 3) + .1 * i for i in range(50)]
    for sup in (True, False):
        s, b = CS.line(y, sup)
        d = [(v - b - s * i) * (1 if sup else -1) for i, v in enumerate(y)]
        assert min(d) == pytest.approx(0, abs=1e-9)
        s2, b2 = CS.line([v * 7 for v in y], sup)
        assert (s2, b2) == (pytest.approx(7 * s), pytest.approx(7 * b))


def test_double_top_and_its_mirror():
    leg = lambda a, b, n: [a + (b - a) * i / n for i in range(n)]   # noqa: E731
    c = leg(80, 80, 10) + leg(80, 100, 10) + leg(100, 90, 8) + leg(90, 100, 8) + leg(100, 90.5, 14) + [88]
    top = CS.read(*ohlc(c))
    assert ("이중 꼭대기", -1) in top["signals"]
    o, h, l, k = ohlc(c)
    low = CS.read(*[[1 / v for v in z] for z in (o, l, h, k)])
    assert ("이중 바닥", 1) in low["signals"]


def test_shape_needs_enough_clean_bars():
    assert CS.read(*ohlc([1.0] * 50)) is None and CS.read(*ohlc([1.0] * 51)) is None and CS.read(*ohlc([0.0] * 51)) is None
    assert ce.shape_words(bars([1.0] * 80)) == "읽을 수 없음"


def test_extra_and_past_mode_does_not_read_todays_crowd(monkeypatch, capsys):
    x = ce.extra(bars([1.01**i for i in range(80)]))
    assert x["er"] == pytest.approx(1) and x["z"] > 1 and x["atr_pct"] > 0
    step = {"15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}
    def fake(path, **p):
        assert path == "klines"                                              # 과거 시점이면 지금의 펀딩·쏠림을 섞지 않는다
        return [[p["endTime"] - (p["limit"] - i) * step[p["interval"]] * 1000] + [5 + math.sin(i / 4)] * 4 + [1.0] for i in range(p["limit"])]
    monkeypatch.setattr(ce, "fetch", fake)
    assert ce.main(["x", "MAGMAUSDT", "2026-12-31T05:00"]) == 0
    out = capsys.readouterr().out
    assert out.count("모양:") == 4 and "쏠림" not in out
