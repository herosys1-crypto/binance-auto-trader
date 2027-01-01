"""Fix 609 불변식 C1~C4 (services/shape_follow.py 머리말). 모양 신호는 봉마다 켜고 끄는 가짜로 바꿔 거래 이어가기만 깊게 본다."""
from unittest.mock import patch

from hypothesis import given, strategies as st

from app.services import shape_follow as F

H, T0 = F.H1, 1_800_000_000_000 // 86_400_000 * 86_400_000
N = 130


@st.composite
def worlds(draw):
    sig = {m: set(draw(st.lists(st.integers(0, N - 1), max_size=25))) for m in F.RULES}
    px = [draw(st.floats(.5, 2)) for _ in range(8)]
    hole = draw(st.one_of(st.none(), st.integers(0, N - 1)))
    bars = [{"t": T0 + k * H, "o": px[k % 8], "h": 9.0, "l": .1, "c": px[(k * 3 + 1) % 8], "qv": 1.0} for k in range(N) if k != hole]
    return sig, bars, hole


def fake(sig): return patch.object(F, "signal", lambda run, i, mode, listed: (run[i]["t"] - T0) // H in sig[mode] and ((run[i]["t"] // H + 1) % F.RULES[mode].tf == 0))
def opens(bars, upto): return {b["t"]: b["o"] for b in bars if b["t"] <= upto + H}


def feed(bars, cuts, late=False):
    """cuts 마다 끊어서 처리 — 워커처럼 마지막 거래만 기억하고, 시가를 기다리던 자리로 돌아간다."""
    last, ev, since = {}, [], T0
    for k in cuts:
        up = T0 + k * H
        w = F.walk([b for b in bars if b["t"] <= up], last, since, up, opens(bars, up - H if late and k != cuts[-1] else up), 0)
        for e in w["events"]:
            last[e["mode"]] = {"entry": e["entry"], "entry_t": e["entry_t"], "end": e.get("end")}
        ev += w["events"]
        if not w["gap"]:                                                     # 워커처럼: 빠진 봉이 있으면 자리를 옮기지 않는다
            since = up + H if w["dropped_at"] is None else w["dropped_at"]
    return ev, last


key = lambda ev: sorted((e["mode"], e["entry_t"], e["kind"], e.get("price", e["entry"]), e.get("end", 0)) for e in ev)   # noqa: E731


@given(worlds(), st.lists(st.integers(0, N - 2), max_size=12), st.booleans())
def test_c2_split_equals_whole_and_twice_adds_nothing(w, cuts, late):       # late = 다음 봉 시가가 늘 한 회차 늦게 온다
    sig, bars, hole = w
    end = (bars[-1]["t"] - T0) // H
    with fake(sig):
        a, last = feed(bars, [end])
        b, _ = feed(bars, sorted({c for c in cuts if c < end}) + [end], late)
        assert key(a) == key(b)
        again = F.walk(bars, last, T0, T0 + end * H, opens(bars, T0 + end * H), 0)
        assert again["events"] == []


@given(worlds(), st.integers(1, N - 2))
def test_c1_future_bars_do_not_change_the_past(w, k):
    sig, bars, _ = w
    up = T0 + k * H
    with fake(sig):
        a = F.walk([b for b in bars if b["t"] <= up], {}, T0, up, opens(bars, up), 0)["events"]
        b = F.walk(bars, {}, T0, T0 + (N - 1) * H, opens(bars, T0 + (N - 1) * H), 0)["events"]
    at = lambda e: e["end"] if e["kind"] == "close" else e["entry_t"]   # noqa: E731
    assert key(a) == key([e for e in b if at(e) <= up + H])


@given(worlds())
def test_c3_no_overlap_and_c4_no_guess(w):
    sig, bars, hole = w
    up = bars[-1]["t"]
    with fake(sig):
        ev = F.walk(bars, {}, T0, up, opens(bars, up), 0)["events"]
        for m, g in F.RULES.items():
            t = [e["entry_t"] for e in ev if e["kind"] == "open" and e["mode"] == m]
            assert all(b - a >= g.hold * H for a, b in zip(t, t[1:]))
        by = {b["t"]: b["c"] for b in bars}
        for e in ev:
            if e["kind"] == "close":
                assert e["price"] == by[e["end"] - H] and e["end"] - e["entry_t"] == F.RULES[e["mode"]].hold * H
        if hole is not None and 0 < hole < N - 1:
            x = {"cs_tri": {"entry": 1.0, "entry_t": T0 + (hole - 23) * H, "end": None}}
            r = F.walk(bars, x, T0, up, opens(bars, up), 0)
            assert r["gap"] and not any(e["mode"] == "cs_tri" for e in r["events"])


@given(st.lists(st.sampled_from([0, -1.0, float("nan"), float("inf"), 1.0, 5.0, None]), min_size=5, max_size=5), st.integers(0, 810))
def test_broken_values_never_raise(v, k):
    bars = [{"t": T0 + i * H, "o": 1.0, "h": 4.0 if i > 700 else 1.0, "l": 1.0, "c": 1.0, "qv": 1e6} for i in range(811)]
    bars[k] = {**bars[k], **dict(zip(("o", "h", "l", "c", "qv"), v))}
    F.walk(bars, {"cs_tri": {"entry": 1.0, "entry_t": T0 + 780 * H, "end": None}}, T0 + 800 * H, bars[-1]["t"], {}, 0)


@given(worlds(), st.sampled_from(list(F.RULES)), st.integers(0, N - 1))
def test_one_shape_never_changes_the_other(w, mode, k):
    """열린 거래·빠진 봉으로 한 모양이 멈춰도 다른 모양의 거래는 같다."""
    sig, bars, _ = w
    up = bars[-1]["t"]
    with fake(sig):
        a = F.walk(bars, {}, T0, up, opens(bars, up), 0)["events"]
        b = F.walk(bars, {mode: {"entry": 1.0, "entry_t": T0 + k * H, "end": None}}, T0, up, opens(bars, up), 0)["events"]
    assert key([e for e in a if e["mode"] != mode]) == key([e for e in b if e["mode"] != mode])


@given(st.floats(1e-9, 1e9), st.floats(.01, 100), st.floats(-.1, .1))
def test_net_pct(entry, mult, f):
    base = F.net_pct(entry, entry * mult, 0.0)
    assert abs(base - ((mult - 1) * 100 - 0.2)) < 1e-6 * max(1, mult * 100)
    assert abs(base - F.net_pct(entry, entry * mult, f) - 100 * f) < 1e-6 * max(1, mult * 100)


@given(*[st.sampled_from([0, -1.0, float("nan"), float("inf"), None, 1e308, 1.0])] * 3)
def test_net_pct_never_raises(a, b, c):
    r = F.net_pct(a, b, c)
    good = all(isinstance(v, float) and 0 < v < 1e15 for v in (a, b)) and c is not None and abs(c) < 1e300
    assert (r is not None) == good


@given(st.integers(0, 50), st.floats(.97, 1.03), st.lists(st.floats(.5, 20), min_size=12, max_size=12), st.booleans())
def test_real_rules_ignore_the_future(k, wobble, future, four):
    """가짜가 아닌 실제 규칙(3배·720봉·모양)으로: 판정 시점 뒤의 봉과 시가를 마음대로 바꿔도 그때까지의 신호는 같다."""
    from tests.test_fix609_shape_follow import bar, bounce, triangle
    b = (bounce if four else triangle)()
    j = len(b) - 1 - k
    b[j] = {**b[j], **{z: b[j][z] * wobble for z in "ohlc"}}
    up, n = b[-1]["t"], len(b)
    b0, op = b[0]["t"], {x["t"]: x["o"] for x in b} | {up + H: 4.0}
    later = b + [bar(n + i, x, x, x, x) for i, x in enumerate(future)]
    a = F.walk(b, {}, b0, up, op, 0)["events"]
    z = F.walk(later, {}, b0, later[-1]["t"], {x["t"]: x["o"] for x in later} | op, 0)["events"]
    assert key(a) == key([e for e in z if (e["end"] if e["kind"] == "close" else e["entry_t"]) <= up + H])
    r = F.runs(b, up)[up][0]
    m = F.merged(r, len(r) - 1, 4)
    assert m is None or (len(r) % 4) or [m[0][-1], m[1][-1], m[2][-1], m[3][-1]] == [b[-4]["o"], max(x["h"] for x in b[-4:]), min(x["l"] for x in b[-4:]), b[-1]["c"]]
