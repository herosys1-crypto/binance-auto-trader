"""Fix 598 불변식 L1~L4 (services/newpeak_ladder.py 머리말)."""
import copy

import pytest
from hypothesis import given, strategies as st

from app.services import newpeak_ladder as L

T0 = 1_700_006_400_000 // L.H4 * L.H4


def walk(steps):
    out, p = [], 100.0
    for k, (r, w, gap) in enumerate(steps):
        o = p
        p = max(p * (1 + r), 1e-3)
        if not gap:
            out.append({"t": T0 - L.H4 + k * L.H1, "o": o, "h": max(o, p) * (1 + w), "l": min(o, p) * (1 - w), "c": p, "qv": 1e6})
    return out


step = st.tuples(st.floats(-0.08, 0.10), st.floats(0, 0.04), st.sampled_from([False] * 30 + [True]))
series = st.lists(step, min_size=60, max_size=260).map(walk)


@given(series, st.integers(10, 250))
def test_l1_no_lookahead(bars, n):
    before = copy.deepcopy(bars)
    full, cut = L.replay(T0, 105.0, bars), L.replay(T0, 105.0, bars[:n])
    assert bars == before
    done = [(g["stage"], g["entry_t"], g["entry"]) for g in cut["legs"]]
    assert [(g["stage"], g["entry_t"], g["entry"]) for g in full["legs"]][:len(done)] == done
    for a, b in zip(cut["legs"], full["legs"]):
        if a["closed"]:
            assert a == b
    if cut["over"]:
        assert full == cut


@given(series)
def test_l2_l3_new_peak_only(bars):
    r = L.replay(T0, 105.0, bars)
    legs = r["legs"]
    assert len(legs) <= 4 and sum(L.STAGES[g["stage"] - 1] for g in legs) <= 4000
    for a, b in zip(legs, legs[1:]):
        upto = max([105.0] + [x["h"] for x in bars if T0 <= x["t"] < a["entry_t"] and x["t"] // L.H4 * L.H4 + L.H4 <= a["entry_t"]
                              and sum(y["t"] // L.H4 == x["t"] // L.H4 for y in bars) == 4])
        between = [x for x in bars if a["entry_t"] // L.H4 * L.H4 <= x["t"] < b["entry_t"]]
        assert max(x["h"] for x in between) > upto                               # 새 최고점
        assert any(x["c"] >= a["entry"] for x in between)


@given(series)
def test_l4_money_adds_up(bars):
    r = L.replay(T0, 105.0, bars)
    if r["legs"] and all(g["closed"] for g in r["legs"]):
        assert sum(L.STAGES[g["stage"] - 1] * L.leg_pct(g["entry"], g["exit"]) / 100 for g in r["legs"]) == pytest.approx(r["real"], rel=1e-6, abs=1e-6)
