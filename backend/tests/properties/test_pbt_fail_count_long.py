"""Fix 610 불변식 N1~N4 (services/fail_count_long.py 머리말)."""
from hypothesis import given, strategies as st

from app.services import fail_count_long as F

H, T0 = F.H1, 1_790_000_000_000 // F.H1 * F.H1
STEP = st.sampled_from([-.3, -.16, -.06, -.02, 0., .02, .06, .16, .3])
WALKS = st.lists(st.tuples(STEP, st.sampled_from([0., .03, .2]), st.sampled_from([0., .03, .2])), min_size=5, max_size=70)


def build(steps):
    b = [{"t": T0 + k * H, "o": 1., "h": 1., "l": 1., "c": 1., "qv": 1e6} for k in range(720)]
    p = 3.3
    for i, (d, u, w) in enumerate(steps):
        o, c = p, max(.5, p * (1 + d)); p = c
        b.append({"t": T0 + (720 + i) * H, "o": o, "h": max(o, c) * (1 + u), "l": min(o, c) * (1 - w), "c": c, "qv": 1e6})
    return b


def opens(b):
    return {x["t"]: x["o"] for x in b}


def once(b, upto=None):
    return F.walk(b, [], [], T0, b[-1]["t"] if upto is None else upto, opens(b))


def step(S, L, ev):
    """사건을 DB 처럼 쌓는다."""
    for e in ev:
        if e["kind"] == "open":
            (S if e["mode"] == F.SCOUT else L).append({"mode": e["mode"], "entry": e["entry"], "entry_t": e["entry_t"], "top": e["top"], "end": None, "why": None})
        else:
            x = next(x for x in S + L if x["mode"] == e["mode"] and x["entry_t"] == e["entry_t"] and x["end"] is None); x["end"], x["why"], x["px"] = e["end"], e["why"], e["price"]


def live(L):
    return [x for x in L if x["end"] is None]


@given(WALKS, st.integers(0, 69))
def test_n1_the_future_does_not_change_the_past(steps, cut):
    b = build(steps); k = T0 + (720 + min(cut, len(steps) - 1)) * H
    a = F.walk([x for x in b if x["t"] <= k], [], [], T0, k, opens(b)); z = once(b, k)
    assert a == z
    full = [e for e in once(b)["events"] if (e["end"] if e["kind"] == "close" else e["entry_t"]) <= k + H]
    assert full == a["events"]


@given(WALKS, st.lists(st.integers(1, 9), min_size=1, max_size=70))
def test_n2_any_split_and_repeats_give_the_same_trades(steps, parts):
    b = build(steps); S, L, at, end = [], [], T0 + 719 * H, b[-1]["t"]; op = opens(b)
    for n in parts + [999]:
        up = min(end, at + n * H)
        if up <= at: break
        w = F.walk([x for x in b if x["t"] <= up], S, live(L), at + H, up, {t: p for t, p in op.items() if t <= up + H}); step(S, L, w["events"])
        again = F.walk([x for x in b if x["t"] <= up], S, live(L), at + H, up, {t: p for t, p in op.items() if t <= up + H})
        assert again["events"] == []
        at = up if w["dropped_at"] is None else w["dropped_at"] - H
    A, B = [], []; step(A, B, once(b)["events"])
    assert key(S + L) == key(A + B)


def key(X):
    return sorted(((x["mode"], x["entry_t"], x["entry"], x["end"] or 0, x["why"] or "", x.get("px") or 0) for x in X))


@given(WALKS)
def test_n3_scouts_do_not_overlap_and_longs_follow_the_second_and_third_stop(steps):
    ev = once(build(steps))["events"]; S, L = [], []; step(S, L, ev)
    assert all(a["end"] is not None and a["end"] <= z["entry_t"] for a, z in zip(S, S[1:]))
    want, n, prev = [], 0, None
    for x in S:
        n = n if prev and prev["why"] == "손절" and x["entry_t"] - prev["entry_t"] <= F.CHAIN else 0
        if n: assert x["top"] > prev["top"]
        if x["why"] == "손절":
            n += 1
            if n in F.LONGS: want.append((F.LONGS[n], x["end"]))
        prev = x
    assert [(x["mode"], x["entry_t"]) for x in L] == want


@given(WALKS, st.integers(0, 69))
def test_n4_a_missing_bar_never_closes_by_guess(steps, hole):
    b = build(steps); k = T0 + (720 + min(hole, len(steps) - 1)) * H; cut = [x for x in b if x["t"] != k]
    for e in F.walk(cut, [], [], T0, b[-1]["t"], opens(cut))["events"]:
        if e["kind"] == "close": assert not e["entry_t"] <= k < e["end"]
    before = [e for e in once(b)["events"] if (e["end"] if e["kind"] == "close" else e["entry_t"]) < k]
    assert F.walk(cut, [], [], T0, b[-1]["t"], opens(cut))["events"][:len(before)] == before


@given(WALKS)
def test_the_generator_really_reaches_the_longs(steps):
    w = once(build([(0., .03, 0.), (-.02, 0., 0.), (.16, .03, 0.), (.16, .03, 0.), (-.02, 0., 0.), (.3, .03, 0.), (.06, 0., 0.)] + steps))
    assert any(e["mode"] == "fc_l3" for e in w["events"])
