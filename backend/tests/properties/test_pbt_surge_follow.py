"""Fix 606 불변식 F1~F4 (services/surge_follow.py 머리말)."""
import random

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.services import surge_follow as F

T0 = 1_700_006_400_000 // F.M15 * F.M15
N = 60
BOX = ((-60, 160), (20, 100), (-150, 400), (-50, 50), (-50, 50))
TIER = st.sampled_from([F.Tier("L", 1, "up", 0.0, 9.0, BOX, 0.12, 0.36), F.Tier("S", -1, "up", 0.0, 9.0, BOX, 0.05, 0.10), F.Tier("D", 1, "down", 0.0, 1.0, BOX, 0.12, 0.24)])


@pytest.fixture(autouse=True, scope="module")
def _small():
    """규칙 숫자를 작게 줄여 신호가 자주 나게 한다(구조 시험)."""
    keep = {k: getattr(F, k) for k in ("N7", "NEED", "N24", "MIN_QV", "HOLD")}
    F.N7, F.NEED, F.N24, F.MIN_QV, F.HOLD = 10, 21, 5, 1.0, 8
    yield
    for k, v in keep.items():
        setattr(F, k, v)


def series(seed: int, hole: int | None = None) -> list[dict]:
    rnd, p, out = random.Random(seed), 100.0, []
    for k in range(N):
        o, c = p, max(1.0, p * (1 + rnd.gauss(0.005, 0.06)))
        out.append({"t": T0 + k * F.M15, "o": o, "h": max(o, c) * (1 + rnd.random() * 0.05), "l": min(o, c) * (1 - rnd.random() * 0.05), "c": c, "qv": 10.0})
        p = c
    if hole is not None:
        del out[hole]
    return out


def play(bars, cuts, tier):
    """워커처럼 나눠 처리한다 — 열린 거래와 마지막 끝을 이어 준다."""
    ops = {b["t"]: b["o"] for b in bars}
    pos, busy, ev, last = None, 0, [], T0 - F.M15
    for k in cuts:
        up = T0 + k * F.M15
        w = F.walk([b for b in bars if b["t"] <= up], pos, busy, last + F.M15, up, {t: o for t, o in ops.items() if t <= up + F.M15}, None, tier)
        for e in w["events"]:
            ev.append(e)
            if e["kind"] == "open":
                pos = (e["entry"], e["entry_t"])
            else:
                pos, busy = None, e["end"]
        last = up
    return ev


@settings(deadline=None)
@given(st.integers(0, 10**6), st.lists(st.integers(20, N - 2), max_size=6), TIER)
def test_split_or_whole_is_the_same_and_one_at_a_time(seed, cuts, tier):
    bars = series(seed)
    whole, parts = play(bars, [N - 2], tier), play(bars, sorted(set(cuts)) + [N - 2], tier)
    assert whole == parts                                                           # F2
    assert [e["kind"] for e in whole] == ["open", "close"] * (len(whole) // 2) + ["open"] * (len(whole) % 2)
    end = 0
    for e in whole:
        if e["kind"] == "open":
            assert e["entry_t"] >= end and e["entry_t"] == e["signal_t"] + F.M15      # F3
        else:
            end = e["end"]
            assert e["entry_t"] < end <= e["entry_t"] + F.HOLD * F.M15


@settings(deadline=None)
@given(st.integers(0, 10**6), st.integers(20, N - 1), TIER)
def test_no_lookahead(seed, k, tier):
    bars = series(seed)
    up = T0 + k * F.M15
    assert F.signal_times(bars[:k + 1], T0, up, tier) == F.signal_times(bars, T0, up, tier)        # F1
    assert F.replay(100.0, T0 + 5 * F.M15, bars[:k + 1], up, tier) == F.replay(100.0, T0 + 5 * F.M15, bars, up, tier)


@settings(deadline=None)
@given(st.integers(0, 10**6), st.integers(0, N - 1), st.integers(0, N - 10), TIER)
def test_hole_never_guesses(seed, hole, start, tier):
    bars, t0 = series(seed, hole), T0 + start * F.M15
    whole = F.replay(100.0, t0, series(seed), T0 + (N - 1) * F.M15, tier)
    r = F.replay(100.0, t0, bars, T0 + (N - 1) * F.M15, tier)
    assert r == whole if not start <= hole < start + F.HOLD or (whole["closed"] and T0 + hole * F.M15 >= whole["end"]) else r["gap"] and not r["closed"]      # F4


@settings(deadline=None)
@given(st.integers(0, 10**6), st.integers(0, N - 1), st.sampled_from([float("nan"), float("inf"), 0.0, -1.0, None]), TIER)
def test_broken_values_do_not_raise(seed, k, bad, tier):
    bars = series(seed)
    bars[k]["l"] = bad
    F.walk(bars, None, 0, T0, T0 + N * F.M15, {b["t"]: b["o"] for b in bars}, None, tier)
