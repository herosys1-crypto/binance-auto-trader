"""Fix 607 불변식 T1~T5 (services/tier_flip.py 머리말)."""
import random

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.services import tier_flip as F

T0 = 1_700_006_400_000 // F.H1 * F.H1
N = 90
SEED, CUTS = st.integers(0, 10**6), st.lists(st.integers(0, N - 2), max_size=12)


@pytest.fixture(autouse=True, scope="module")
def _small():
    """규칙 숫자를 작게 줄여 신호·뒤집기가 자주 나게 한다(구조 시험)."""
    names = ("N7", "N30", "N24", "WARM", "MIN_QV", "IDLE_END", "MULT", "LEGS")
    keep = {k: getattr(F, k) for k in names}
    F.N7, F.N30, F.N24, F.WARM, F.MIN_QV, F.IDLE_END, F.MULT = 6, 12, 3, 8, 1.0, 14, (1.05, 1.15, 1.25)
    F.LEGS = {m: F.Leg(g.name, g.side, 0.06, 0.08, 7 if g.side < 0 else 8) for m, g in keep["LEGS"].items()}
    yield
    for k, v in keep.items():
        setattr(F, k, v)


def series(seed, hole=None):
    rnd, p, out = random.Random(seed), 100.0, []
    for k in range(N):
        o, c = p, max(1.0, p * (1 + rnd.gauss(0.004, 0.05)))
        out.append({"t": T0 + k * F.H1, "o": o, "h": max(o, c) * (1 + rnd.random() * 0.03), "l": min(o, c) * (1 - rnd.random() * 0.03), "c": c, "qv": 10.0})
        p = c
    if hole is not None:
        del out[hole]
    return out


def current(rows):
    k = max((i for i, x in enumerate(rows) if x["mode"] == F.SHORTS[0]), default=len(rows))
    return rows[k:]


def play(bars, cuts):
    """워커처럼 나눠 처리한다 — DB 행 대신 목록."""
    rows, last = [], T0 - F.H1
    for k in cuts:
        up = T0 + k * F.H1
        w = F.walk([b for b in bars if b["t"] <= up], current(rows), last + F.H1, up, {b["t"]: b["o"] for b in bars if b["t"] <= up + F.H1}, True)
        for e in w["events"]:
            if e["kind"] == "open":
                rows.append({"mode": e["mode"], "signal_t": e["signal_t"], "entry": e["entry"], "entry_t": e["entry_t"], "end": None, "why": None})
            else:
                assert rows[-1]["entry_t"] == e["entry_t"] and rows[-1]["end"] is None
                rows[-1].update(end=e["end"], why=e["why"], price=e["price"])
        last = up
    return rows


@settings(max_examples=300, deadline=None)
@given(SEED, CUTS)
def test_split_equals_whole(seed, cuts):                                        # T1 · T2
    b = series(seed)
    assert play(b, sorted(set(cuts)) + [N - 2]) == play(b, [N - 2])


@settings(max_examples=150, deadline=None)
@given(SEED, st.integers(20, N - 3))
def test_future_does_not_change_past(seed, k):                                  # T1
    b = series(seed)
    a, z = play(b[:k + 2], [k]), play(b, [N - 2])
    assert [x["entry_t"] for x in a] == [x["entry_t"] for x in z][:len(a)]
    assert all(x == y for x, y in zip(a, z) if x["end"] is not None)


@settings(max_examples=150, deadline=None)
@given(SEED, st.integers(0, N - 2))
def test_reprocessing_adds_nothing(seed, back):                                 # T2 자리 기록이 뒤로 가도
    b = series(seed)
    rows = play(b, [N - 2])
    up = T0 + (N - 2) * F.H1
    ops = {x["t"]: x["o"] for x in b}
    assert F.walk([x for x in b if x["t"] <= up], current(rows), T0 + back * F.H1, up, ops, True)["events"] == []


@settings(max_examples=300, deadline=None)
@given(SEED)
def test_order_of_legs(seed):                                                   # T3 · T4
    rows = play(series(seed), [N - 2])
    for a, b in zip(rows, rows[1:]):
        assert a["end"] is not None and b["entry_t"] >= a["end"]
        flip = a["mode"] == F.SHORTS[0] and a["why"] == "손절"
        assert (b["mode"] == F.LONG1) == flip
        if flip:
            assert b["entry_t"] == a["end"]
        if b["mode"] in F.SHORTS[1:]:
            prev = [x["mode"] for x in rows[:rows.index(b)] if x["mode"] in F.SHORTS][-1]
            assert F.SHORTS.index(b["mode"]) == F.SHORTS.index(prev) + 1


@settings(max_examples=200, deadline=None)
@given(SEED, st.integers(15, N - 4))
def test_hole_never_closes_by_guess(seed, hole):                                # T5
    whole, cut = series(seed), series(seed, hole)
    ht = T0 + hole * F.H1
    for x in play(cut, [N - 2]):
        if x["end"] is not None:
            assert not x["entry_t"] <= ht < x["end"]
    assert len(whole) == len(cut) + 1


@settings(max_examples=150, deadline=None)
@given(SEED, st.integers(0, N - 1), st.sampled_from(["o", "h", "l", "c", "qv"]), st.sampled_from([float("nan"), float("inf"), 0.0, -1.0, None]))
def test_broken_values_do_not_raise(seed, k, f, v):
    b = series(seed)
    b[k] = {**b[k], f: v}
    F.walk(b, [], T0, T0 + (N - 2) * F.H1, {x["t"]: x["o"] for x in b}, True)
    F.short_history(b, T0, T0 + (N - 2) * F.H1, True)


def test_small_rules_really_exercise_everything():
    seen, whys = set(), set()
    for s in range(300):
        for x in play(series(s), [N - 2]):
            seen.add(x["mode"])
            whys.add(x["why"])
    assert seen == set(F.LEGS) and {"손절", "익절", "기한"} <= whys
