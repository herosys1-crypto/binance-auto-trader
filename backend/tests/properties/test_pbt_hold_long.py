"""Fix 611 불변식 H1~H5 (services/hold_long.py 머리말). 720봉 보유는 그대로 두고, 봉 경로는 급등·폭락·익절이 섞이게 만든다."""
from hypothesis import given, strategies as st

from app.services import hold_long as F

H, T0 = F.H1, 1_790_000_000_000 // F.H1 * F.H1
STEP = st.sampled_from([-.9, -.3, -.05, 0., .02, .1, .35, .6])
WALKS = st.lists(st.tuples(STEP, st.sampled_from([1, 1, 4, 30]), st.sampled_from([0., .1, .6])), min_size=4, max_size=60)
SRC = st.lists(st.tuples(st.sampled_from(["fc_l3", "fc_l4"]), st.integers(0, 55)), max_size=8, unique=True)


def build(steps, first=.35):
    b = [{"t": T0 + k * H, "o": 1., "h": 1., "l": 1., "c": 1., "qv": 1e6} for k in range(725)]
    p = 1.
    for i, (d, v, u) in enumerate([(first, 40, 0.), *steps]):
        o, c = p, max(1e-4, p * (1 + d)); p = c
        b.append({"t": T0 + (725 + i) * H, "o": o, "h": max(o, c) * (1 + u), "l": min(o, c), "c": c, "qv": v * 1e6})
    return b


def sources(b, src):
    at = {x["t"]: x["o"] for x in b}
    return [{"mode": m, "entry": at[T0 + (725 + k) * H], "entry_t": T0 + (725 + k) * H} for m, k in src if T0 + (725 + k) * H in at]


def once(b, src=(), upto=None, btc=None):
    return F.walk(b, [], {}, sources(b, src), T0, b[-1]["t"] if upto is None else upto, {x["t"]: x["o"] for x in b}, btc or {x["t"]: True for x in b})


def run(b, src, parts):
    """워커처럼 나눠 처리하고 행으로 쌓는다. 회차마다 같은 입력으로 한 번 더 불러 새 사건이 없는지 본다."""
    rows, at, end, allsrc = [], T0 + 723 * H, b[-1]["t"], sources(b, src)
    for n in [*parts, 999]:
        up = min(end, at + n * H)
        if up <= at:
            break
        seen = [x for x in b if x["t"] <= up]
        for turn in range(2):
            held = [{k: x[k] for k in ("mode", "entry", "entry_t", "steps")} for x in rows if x["end"] is None]
            ends = {m: max(x["end"] for x in rows if x["mode"] == m) for m in {x["mode"] for x in rows} if all(x["end"] is not None for x in rows if x["mode"] == m)}
            w = F.walk(seen, held, ends, [x for x in allsrc if x["entry_t"] <= up], at + H, up, {x["t"]: x["o"] for x in b if x["t"] <= up + H}, {x["t"]: True for x in seen})
            assert turn == 0 or w["events"] == []
            for e in w["events"]:
                if e["kind"] == "open":
                    rows.append({"mode": e["mode"], "entry": e["entry"], "entry_t": e["entry_t"], "steps": 1, "end": None, "why": None, "price": None})
                elif e["kind"] == "add":
                    x = next(x for x in rows if x["mode"] == e["mode"] and x["end"] is None)
                    assert e["step"] == x["steps"] + 1
                    x["steps"] = e["step"]
                else:
                    next(x for x in rows if x["mode"] == e["mode"] and x["end"] is None).update(end=e["end"], why=e["why"], price=e["price"])
        at = up if w["dropped_at"] is None else w["dropped_at"] - H
    return sorted(rows, key=lambda x: (x["entry_t"], x["mode"]))


@given(WALKS, SRC, st.integers(0, 60))
def test_h1_the_future_does_not_change_the_past(steps, src, cut):
    b = build(steps); k = T0 + (725 + min(cut, len(steps))) * H; op, up = {x["t"]: x["o"] for x in b}, {x["t"]: True for x in b}; s = [x for x in sources(b, src) if x["entry_t"] <= k]
    assert F.walk([x for x in b if x["t"] <= k], [], {}, s, T0, k, op, up) == F.walk(b, [], {}, s, T0, k, op, up)


@given(WALKS, SRC, st.lists(st.integers(1, 9), min_size=1, max_size=60))
def test_h2_any_split_and_repeats_give_the_same_trades(steps, src, parts):
    b = build(steps)
    assert run(b, src, parts) == run(b, src, [])


@given(WALKS, SRC)
def test_h3_one_at_a_time_no_stop_and_floor(steps, src):
    ev = once(build(steps), src)["events"]
    for m in F.LEGS:
        x = [e for e in ev if e["mode"] == m and e["kind"] != "add"]
        assert [e["kind"] for e in x] == ["open", "close"] * (len(x) // 2) + ["open"] * (len(x) % 2)
        assert all(a["end"] <= z["entry_t"] for a, z in zip(x[1::2], x[2::2]))
    assert {e["why"] for e in ev if e["kind"] == "close"} <= {"익절", "기한"}
    assert all(F.net_pct(e["mode"], e["entry"], e["price"], f) >= -100 for e in ev if e["kind"] == "close" for f in (-.5, 0., 2.))


@given(WALKS, SRC, st.floats(0, 3))
def test_h5_ladder_order_money_and_loss_floor(steps, src, f):
    b = build(steps)
    for m, g in F.LEGS.items():
        if not isinstance(g, F.Ladder):
            continue
        for x in [{"entry": 1.0, "entry_t": T0 + 720 * H}, *({"entry": s["entry"], "entry_t": s["entry_t"]} for s in sources(b, src))]:
            r = F.climb(g, x["entry"], x["entry_t"], b, b[-1]["t"])
            z = r["fills"]
            assert [a for _, _, a in z] == list(F.SIZES[:len(z)]) and sum(a for _, _, a in z) <= F.RESERVE and [t for t, _, _ in z] == sorted(t for t, _, _ in z)
            assert all((p <= x["entry"] if g.way < 0 else p >= x["entry"]) for _, p, _ in z)
            if r["closed"]:
                usdt, pct = F.ladder_pct(z, r["price"], lambda t: f)
                assert usdt >= -sum(a for _, _, a in z) and -100 <= pct
                assert r["why"] != "익절" or F.ladder_pct(z, r["price"], lambda t: 0)[0] > 0


@given(WALKS, SRC, st.integers(1, 59))
def test_h4_holes_never_guess_a_close(steps, src, k):
    b = build(steps); t = T0 + (725 + min(k, len(steps))) * H; full, cut = once(b, src)["events"], F.walk([x for x in b if x["t"] != t], [], {}, sources(b, src), T0, b[-1]["t"], {x["t"]: x["o"] for x in b}, {x["t"]: True for x in b})
    for e in cut["events"]:
        if e["kind"] == "close":
            assert not e["entry_t"] <= t < e["end"]
    early = lambda ev: [e for e in ev if (e["end"] if e["kind"] == "close" else e["t"] + H if e["kind"] == "add" else e["entry_t"]) <= t]   # noqa: E731
    assert early(cut["events"]) == early(full)


def test_the_generator_really_opens_and_closes():
    ev = once(build([(.02, 1, 0.), (.6, 1, .1), (-.9, 1, 0.)]), [("fc_l4", 1), ("fc_l3", 2)])["events"]
    assert {(e["kind"], e["mode"]) for e in ev} >= {("open", "ss_l1x"), ("close", "ss_l1x"), ("open", "fc_l4n"), ("close", "fc_l4n"), ("open", "fc_l3n"), ("add", "fc_l3l"), ("add", "ss_l1l")}
