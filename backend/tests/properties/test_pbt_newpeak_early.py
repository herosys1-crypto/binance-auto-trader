"""Fix 601 불변식 — 1번 신호 전 고점."""
import random

from hypothesis import given, settings, strategies as st

from app.services import newpeak_early as E
from app.services import newpeak_ladder as L
from app.services import pump_flip as PF

T = 1_798_000_000_000 // L.H4 * L.H4


def walk(seed, n, iv, vol, drift):
    g, c, out = random.Random(seed), 100.0, []
    for k in range(n):
        o = c
        c = max(1e-6, o * (1 + g.gauss(drift if k > n - 20 else 0, vol)))
        out.append({"t": T + k * iv, "o": o, "h": max(o, c) * (1 + abs(g.gauss(0, vol / 3))), "l": min(o, c) * (1 - min(.5, abs(g.gauss(0, vol / 3)))), "c": c, "qv": 1e7})
    return out


@settings(deadline=None)
@given(st.integers(0, 10**9), st.floats(.005, .05), st.integers(170, 195))
def test_e1_e2_turn(seed, vol, k):
    b = walk(seed, 200, L.H1, vol, vol / 2)
    got = E.turn(b[:k + 1], b[k]["t"])
    assert got == E.turn(b, b[k]["t"])                                      # E1
    if got:                                                                 # E2
        w = b[k - 167:k + 1]
        assert got["ref"] == max(x["h"] for x in w) == max(x["h"] for x in w[-3:]) and got["price"] == b[k]["c"] < min(b[k]["o"], b[k - 1]["c"])


@settings(deadline=None, max_examples=200)
@given(st.integers(0, 10**9), st.floats(.01, .06), st.floats(.03, .12))
def test_e1_e3_armed_is_necessary_for_strategy1(seed, vol, drift):
    b = walk(seed, 75, L.H4, vol, drift)
    x = PF.indicators(b)
    for i in range(55, 74):
        a = E.armed(b[:i + 1], b[i]["t"])
        assert a == E.armed(b, b[i]["t"])                                   # E1
        own_high = b[i + 1]["h"] > max(q["h"] for q in b[i - 2:i + 1])      # 그 봉 스스로 만든 새 고점은 미리 알 수 없다
        if PF.is_peak_signal(x, i + 1, E.P) and not own_high:
            assert a                                                        # E3
