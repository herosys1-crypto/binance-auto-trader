"""D-148 급등 정점 SHORT · 돌파 LONG 불변식 (Hypothesis).

I1 지표는 인과적: indicators(bars[:n]) == indicators(bars)[:n] (미래 봉이 과거 값을 바꾸지 않는다).
I2 판정은 마지막 봉까지만 본다: on_4h_close(st, b[:i+1]) 결과는 i 뒤 봉과 무관.
I3 손실 상한: 시가 갭이 없으면 청산 ROI ≥ SHORT −(25%×2)−수수료 · LONG −(15%×2)−수수료 (갭은 시가 체결 — 따로 단위 시험).
I4 한 종목 한 포지션: SHORT/LONG 상태에서 on_4h_close 는 새 open 을 내지 않는다.
"""
import pytest

hyp = pytest.importorskip("hypothesis")
from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from app.services import pump_flip as PF  # noqa: E402

H4 = 4 * 3_600_000
STEP = st.floats(min_value=0.7, max_value=1.4, allow_nan=False, allow_infinity=False)


def _bars(steps):
    out, px = [], 1.0
    for i, s in enumerate(steps):
        o, c = px, max(1e-6, px * s)
        out.append({"t": i * H4, "o": o, "h": max(o, c) * 1.01, "l": min(o, c) * 0.99, "c": c})
        px = c
    return out


@settings(max_examples=60, deadline=None)
@given(st.lists(STEP, min_size=50, max_size=90), st.integers(min_value=1, max_value=49))
def test_i1_indicators_causal(steps, n):
    b = _bars(steps)
    full = PF.indicators(b)
    part = PF.indicators(b[:n])
    for x, y in zip(part, full[:n]):
        for k in ("rsi6", "mb", "up", "dn", "hist"):
            assert (x[k] is None and y[k] is None) or abs(x[k] - y[k]) <= 1e-9 * max(1.0, abs(y[k]))


@settings(max_examples=60, deadline=None)
@given(st.lists(STEP, min_size=60, max_size=80), st.lists(STEP, min_size=1, max_size=10), st.lists(STEP, min_size=1, max_size=10))
def test_i2_no_lookahead(base, fut_a, fut_b):
    a, b = _bars(base + fut_a), _bars(base + fut_b)
    i = len(base) - 1
    ia, ib = PF.indicators(a)[:i + 1], PF.indicators(b)[:i + 1]
    s0 = {"mode": "WATCH", "sig_t": 0, "last_sig_t": 0, "hi7": 2.0, "peak": 2.0, "bars": 1, "prior": False}
    for s in (PF.new_state(), s0):
        assert PF.on_4h_close(dict(s), ia, PF.Params()) == PF.on_4h_close(dict(s), ib, PF.Params())


PRICE = st.floats(min_value=0.01, max_value=1000, allow_nan=False, allow_infinity=False)


@settings(max_examples=200, deadline=None)
@given(PRICE, st.lists(st.tuples(st.floats(0.5, 2.0), st.floats(0.5, 2.0)), min_size=1, max_size=50),
       st.sampled_from(["SHORT", "LONG"]))
def test_i3_loss_bound(entry, path, side):
    p = PF.Params()
    if side == "SHORT":
        state = {"mode": "SHORT", "entry": entry, "entry_t": 0, "sl": entry * 1.25, "tp": entry * 0.875}
        floor = -(p.short_max_sl * 100 * p.leverage) - PF.FEE_ROUND_TRIP_PCT * p.leverage
    else:
        state = {"mode": "LONG", "entry": entry, "entry_t": 0, "sl": entry * 0.85, "tp": entry * 1.25}
        floor = -(p.long_sl * 100 * p.leverage) - PF.FEE_ROUND_TRIP_PCT * p.leverage
    for k, (a, b) in enumerate(path):
        hi, lo = entry * max(a, b), entry * min(a, b)
        state, ev = PF.on_15m_bar(state, {"t": k * 900_000, "o": entry, "h": hi, "l": lo, "c": (hi + lo) / 2}, p)
        for e in ev:
            assert e["roi"] >= floor - 1e-6
        if state["mode"] == "IDLE":
            break


@settings(max_examples=60, deadline=None)
@given(st.lists(STEP, min_size=60, max_size=90), st.sampled_from(["SHORT", "LONG"]))
def test_i4_one_position(steps, side):
    b = PF.indicators(_bars(steps))
    s = {"mode": side, "entry": 1.0, "entry_t": 0, "sl": 2.0 if side == "SHORT" else 0.5, "tp": 0.5 if side == "SHORT" else 2.0,
         "sig_t": 0, "last_sig_t": 0}
    for i in range(43, len(b)):
        s2, ev = PF.on_4h_close(dict(s), b[:i + 1], PF.Params())
        assert not [e for e in ev if e["type"] == "open"]
        assert s2["mode"] == side
