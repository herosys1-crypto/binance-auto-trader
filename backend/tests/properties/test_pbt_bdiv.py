"""Fix 586 4시간봉 약세 다이버전스 판정 불변식 (Hypothesis) — 독립 계산과 같은가.

B1 지표: RSI(Wilder 6)·MACD 막대(12/26/9)·OBV·CCI(9, 0.015) 가 이 파일에서 따로 짠 계산과 같다.
B2 판정: signal(done) 이 None 이 아님 ⟺ 따로 짠 7조건이 모두 참. 신호면 전고점 = t−lookback … t−2 의 최대 고가(같으면 나중 봉).
B3 15분 진입 자리 = 볼린저 20/2 상단 × 1.15, 상단 ≥ 마지막 20개 평균.
"""
import math

import pytest

hyp = pytest.importorskip("hypothesis")
from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from app.services import bdiv as D  # noqa: E402


def ref_rsi(c, n=6):
    out = [50.0] * len(c)
    gains = [max(c[i] - c[i - 1], 0) for i in range(1, len(c))]
    loss = [max(c[i - 1] - c[i], 0) for i in range(1, len(c))]
    if len(c) <= n:
        return out
    ag, al = sum(gains[:n]) / n, sum(loss[:n]) / n
    out[n] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    for i in range(n + 1, len(c)):
        ag = (ag * (n - 1) + gains[i - 1]) / n
        al = (al * (n - 1) + loss[i - 1]) / n
        out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def ref_ema(v, n):
    a, e, out = 2 / (n + 1), None, []
    for x in v:
        e = x if e is None else a * x + (1 - a) * e
        out.append(e)
    return out


def ref_hist(c):
    m = [x - y for x, y in zip(ref_ema(c, 12), ref_ema(c, 26))]
    return [x - y for x, y in zip(m, ref_ema(m, 9))]


def ref_obv(b):
    o, out = 0.0, [0.0]
    for p, q in zip(b, b[1:]):
        o += q["v"] * ((q["c"] > p["c"]) - (q["c"] < p["c"]))
        out.append(o)
    return out


def ref_cci(b, n=9):
    out = [0.0] * len(b)
    tp = [(x["h"] + x["l"] + x["c"]) / 3 for x in b]
    for i in range(n - 1, len(b)):
        w = tp[i + 1 - n:i + 1]
        m = sum(w) / n
        md = sum(abs(y - m) for y in w) / n
        out[i] = 0.0 if md == 0 else (tp[i] - m) / (0.015 * md)
    return out


def ref_signal(done, lookback=20, pullback=0.03):
    need = D.WARMUP + lookback + 1
    if len(done) < need:
        return None
    b = done[-need:]
    c = [x["c"] for x in b]
    r, h, ob, cc = ref_rsi(c), ref_hist(c), ref_obv(b), ref_cci(b)
    t = len(b) - 1
    cand = list(range(t - lookback, t - 1))
    top = max(b[i]["h"] for i in cand)
    p = max(i for i in cand if b[i]["h"] == top)
    ok = (any(b[i]["c"] < top * (1 - pullback) for i in range(p + 1, t)) and b[t]["h"] > top and b[t]["v"] < b[p]["v"]
          and r[t] < r[p] and r[t] < r[t - 1] and 0 < h[t] < h[t - 1] and ob[t] < ob[t - 1] and cc[t] < cc[p] and cc[t] < cc[t - 1])
    return p if ok else None


@st.composite
def bars(draw):
    """씨앗값 하나 + 성질(변동폭·거래량 폭·추세)에서 봉을 만든다 — 입력이 작아 줄이기(shrink)가 된다."""
    import random
    rng = random.Random(draw(st.integers(0, 2**32 - 1)))
    vol, drift, vspan = draw(st.sampled_from([0.005, 0.02, 0.06])), draw(st.floats(-0.01, 0.01)), draw(st.sampled_from([1.0, 3.0, 30.0]))
    n = D.need_bars() + draw(st.integers(0, 10))
    px, out = 1.0, []
    for i in range(n):
        o = px
        px = max(1e-6, px * (1 + drift + rng.gauss(0, vol)))
        out.append({"t": i * D.H4, "o": o, "h": max(o, px) * (1 + abs(rng.gauss(0, vol / 2))), "l": min(o, px) * (1 - abs(rng.gauss(0, vol / 2))),
                    "c": px, "v": rng.uniform(1, vspan) * 100})
    return out


def _close(a, b):
    return all(math.isclose(x, y, rel_tol=1e-9, abs_tol=1e-9) for x, y in zip(a, b))


@settings(max_examples=300, deadline=None)
@given(bars())
def test_b1_indicators_match_independent_calc(b):
    c = [x["c"] for x in b]
    assert _close(D.rsi(c), ref_rsi(c)) and _close(D.macd_hist(c), ref_hist(c))
    assert _close(D.obv(b), ref_obv(b)) and _close(D.cci(b), ref_cci(b))


@settings(max_examples=1500, deadline=None)
@given(bars(), st.data())
def test_b2_signal_iff_seven_conditions(b, data):
    # 신호가 나기 쉽도록 절반은 마지막 봉을 전고점 바로 위·아래 마감·작은 거래량으로 만든다
    if data.draw(st.booleans()):
        w = b[-21:-2]
        top = max(x["h"] for x in w)
        last = b[-1]
        last.update(h=top * data.draw(st.floats(1.0001, 1.05)), v=min(x["v"] for x in w) * 0.5)
        last["c"] = min(last["c"], b[-2]["c"] * data.draw(st.floats(0.9, 0.999)))
        last["l"] = min(last["l"], last["c"])
        last["o"] = min(max(last["o"], last["l"]), last["h"])
    s, p = D.signal(b), ref_signal(b)
    assert (s is None) == (p is None)
    if s is not None:
        win = b[-D.need_bars():]
        assert s["peak_t"] == win[p]["t"] and s["peak"] == win[p]["h"] and s["sig_t"] == b[-1]["t"]


@settings(max_examples=300, deadline=None)
@given(st.lists(st.floats(1e-6, 1e6, allow_nan=False), min_size=20, max_size=40))
def test_b3_trigger(cs):
    g = D.trigger15([{"t": i, "o": x, "h": x, "l": x, "c": x, "v": 1} for i, x in enumerate(cs)])
    w = cs[-20:]
    m = sum(w) / 20
    assert g is not None and g["upper"] >= m * (1 - 1e-12) and math.isclose(g["trigger"], g["upper"] * 1.15, rel_tol=1e-12)


@settings(max_examples=300, deadline=None)
@given(st.lists(st.one_of(st.floats(allow_nan=True, allow_infinity=True), st.just(0.0), st.floats(-1e300, 1e300)), min_size=0, max_size=40))
def test_b4_trigger_any_input_is_none_or_finite(cs):
    """B4 0·음수·NaN·inf·극대값이 섞여도 예외 없이 None 이거나, 유한하고 양수인 상단 × 1.15."""
    g = D.trigger15([{"t": i, "o": x, "h": x, "l": x, "c": x, "v": 1} for i, x in enumerate(cs)])
    bad = len(cs) < 20 or not all(math.isfinite(x) and x > 0 for x in cs[-20:])
    if bad:
        assert g is None
    else:
        assert g is not None and math.isfinite(g["upper"]) and g["upper"] > 0 and math.isclose(g["trigger"], g["upper"] * 1.15, rel_tol=1e-12)


@settings(max_examples=200, deadline=None)
@given(bars(), st.sampled_from(["o", "h", "l", "c", "v"]), st.sampled_from([float("nan"), float("inf"), -1.0, 0.0]), st.integers(1, 141))
def test_b5_signal_bad_value_in_window_is_none(b, field, bad, back):
    """B5 판정 창 안 어느 봉이든 NaN·inf·음수(가격은 0 도)가 있으면 신호 없음(None) — 예외도 없다."""
    if field == "v" and bad == 0.0:
        bad = -1.0                                                          # 거래량 0 은 정상 값
    b[-back][field] = bad
    assert D.signal(b) is None
