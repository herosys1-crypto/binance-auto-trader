"""Fix 506·507 불변식 (Hypothesis).

W1 near_signal 은 판정의 필요조건: is_peak_signal(b, i) 이면 near_signal(b[:i]) 의 숫자 조건 3개(48h 상승·볼밴 폭·RSI6)는 충족
   — 「조건 3/4 미만」으로 보인 종목에서 다음 봉 신호가 나는 일은 없다(표가 후보를 숨기지 않는다).
W2 near_signal 은 형식이 늘 같다: met ∈ [0,4] 정수 · hist_down ∈ {0,1,2} · 예외 없음.
W3 재시도 대상 = 최신 마감 4H 미처리 종목: pending_4h 는 process_symbol 이 4H 를 받는 조건(new4)과 같다
   — 재시도가 이미 처리된 종목에 요청을 보내지 않고, 밀린 종목을 빼먹지 않는다.
"""
import pytest

hyp = pytest.importorskip("hypothesis")
from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from app.services import pump_flip as PF  # noqa: E402
from app.workers import pump_flip_worker as W  # noqa: E402
from tests.properties.test_pbt_pump_flip import STEP, _bars  # noqa: E402

H4 = 4 * 3_600_000
PUMPY = st.floats(min_value=0.85, max_value=1.25, allow_nan=False, allow_infinity=False)


@settings(max_examples=80, deadline=None)
@given(st.lists(PUMPY, min_size=50, max_size=120))
def test_w1_near_signal_necessary(steps):
    p = PF.Params()
    b = PF.indicators(_bars(steps))
    for i in range(43, len(b)):
        if PF.is_peak_signal(b, i, p):
            n = PF.near_signal(b[:i], p)
            assert n["rise"] is not None and n["width"] is not None and n["rsi3"] is not None
            assert n["met"] >= 3


@settings(max_examples=80, deadline=None)
@given(st.lists(STEP, min_size=0, max_size=80))
def test_w2_shape(steps):
    n = PF.near_signal(PF.indicators(_bars(steps)), PF.Params())
    assert isinstance(n["met"], int) and 0 <= n["met"] <= 4 and n["hist_down"] in (0, 1, 2)
    assert set(n) == {"rise", "width", "rsi3", "near_high", "met", "hist_down", "gap"} and n["gap"] in (True, False)  # Fix 532 gap


@settings(max_examples=200, deadline=None)
@given(st.integers(min_value=10, max_value=10_000), st.integers(min_value=0, max_value=H4 - 1),
       st.one_of(st.none(), st.integers(min_value=-3, max_value=2)))
def test_w3_pending_matches_fetch_condition(k, off, lag):
    now = k * H4 + off
    st_ = {} if lag is None else {"last4": (k - 2 + lag) * H4 if lag <= 1 else (k - 1) * H4}
    calls = []

    def fetch(sym, iv, n, start=None):
        calls.append(iv)
        return []
    W.process_symbol("X", dict(st_), fetch, now, PF.Params())
    assert W.pending_4h(st_, now) == ("4h" in calls)


@settings(max_examples=80, deadline=None)
@given(st.lists(PUMPY, min_size=45, max_size=110), st.lists(st.integers(min_value=0, max_value=109), max_size=20),
       st.lists(st.integers(min_value=0, max_value=109), max_size=5))
def test_w4_missing_values_same_as_decision(steps, rsi_holes, mb_holes):
    """W4 결측 주입(rsi6=None · mb=0/None): 예외 없음 + W1 그대로 + RSI 결측은 판정과 같게 0 으로 본다."""
    p = PF.Params()
    b = PF.indicators(_bars(steps))
    for k in rsi_holes:
        if k < len(b):
            b[k] = dict(b[k], rsi6=None)
    for j, k in enumerate(mb_holes):
        if k < len(b):
            b[k] = dict(b[k], mb=(0.0 if j % 2 else None))
    for i in range(41, len(b) + 1):
        n = PF.near_signal(b[:i], p)
        assert 0 <= n["met"] <= 4
        if i >= 43:
            want = max((b[k]["rsi6"] or 0.0) for k in range(i - 3, i))
            assert n["rsi3"] == round(want, 1)
        if i < len(b) and i >= 42 and b[i - 1]["mb"] and PF.is_peak_signal(b, i, p):
            assert n["met"] >= 3


def test_w5_first_possible_signal_bar_is_shown():
    """다음 봉이 신호를 낼 수 있는 첫 시점(마지막 봉 index 41)부터 값이 나온다."""
    b = PF.indicators(_bars([1.01] * 42))
    assert PF.near_signal(b, PF.Params())["rise"] is not None
    assert PF.near_signal(b[:41], PF.Params())["rise"] is None


@settings(max_examples=60, deadline=None)
@given(st.lists(PUMPY, min_size=41, max_size=100), st.integers(min_value=-20, max_value=20))
def test_w6_scale_invariant(steps, e):
    """W6 가격 배율 불변: 모든 가격에 2^e 를 곱해도(부동소수점에서 정확한 배율) near_signal 결과가 똑같다."""
    k = 2.0 ** e
    base = _bars(steps)
    scaled = [dict(x, o=x["o"] * k, h=x["h"] * k, l=x["l"] * k, c=x["c"] * k) for x in base]
    a = PF.near_signal(PF.indicators(base), PF.Params())
    b = PF.near_signal(PF.indicators(scaled), PF.Params())
    assert a == b
