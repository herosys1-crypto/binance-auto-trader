"""Fix 596 불변식 B1~B4 (services/breakout_trail.py 머리말)."""
import copy
import random

from hypothesis import given, strategies as st

from app.services import breakout_trail as B

T0 = 1_700_006_400_000 // B.D1 * B.D1


def walk(steps, qv=5e7, p=100.0):
    out = []
    for k, (r, w) in enumerate(steps):
        o = p
        p = max(p * (1 + r), 1e-6)
        out.append({"t": T0 + k * B.D1, "o": o, "h": max(o, p) * (1 + w), "l": min(o, p) * (1 - w), "c": p, "qv": qv + k})
    return out


step = st.tuples(st.floats(-0.12, 0.12), st.floats(0, 0.06))
series = st.lists(step, min_size=170, max_size=200).map(walk)
sides = st.sampled_from(["LONG", "SHORT"])


@given(st.lists(series, min_size=1, max_size=3), st.integers(130, 165))
def test_b1_no_lookahead(ss, d):
    data = {f"S{k}USDT": x for k, x in enumerate(ss)}
    day = T0 + d * B.D1
    before = copy.deepcopy(data)
    full = B.signals(data, day, set(), {})
    cut = B.signals({s: [b for b in x if b["t"] <= day] for s, x in data.items()}, day, set(), {})
    assert full == cut and data == before
    for x in full:
        assert 0.01 < x["dist"] < 0.9


@given(series, sides, st.integers(30, 60), st.floats(0.05, 0.4))
def test_b2_stop_only_tightens_and_replay_is_stable(bars, side, k, dist):
    e, t = bars[k]["o"], bars[k]["t"]
    sl, s, prev = B.first_stop(side, e, dist), 1 if side == "LONG" else -1, None
    end = None
    for j in range(k, len(bars)):
        r = B.replay(side, e, sl, t, bars, bars[j]["t"])
        assert not r["gap"] and r == B.replay(side, e, sl, t, bars[:j + 1], bars[j]["t"])      # 뒤 봉을 보지 않는다
        assert s * (r["stop"] - (prev if prev is not None else sl)) >= -1e-9
        prev = r["stop"]
        if r["closed"]:
            b = next(b for b in bars if b["t"] == r["t"])
            assert b["l"] - 1e-9 <= r["price"] <= b["h"] + 1e-9            # 그날 실제로 있던 가격
            assert s * (r["price"] - r["stop"]) <= 1e-9                     # 손절선보다 좋은 값으로 체결하지 않는다
            end = end or (r["price"], r["t"])
            assert (r["price"], r["t"]) == end                              # 뒤 봉이 늘어도 답이 안 바뀐다
    assert r == B.replay(side, e, sl, t, bars, bars[-1]["t"])


@given(series, sides, st.integers(30, 60), st.integers(0, 100))
def test_b3_missing_bar_is_never_guessed(bars, side, k, off):
    e, t = bars[k]["o"], bars[k]["t"]
    hole = min(k + off, len(bars) - 1)
    sl = B.first_stop(side, e, 0.2)
    whole = B.replay(side, e, sl, t, bars, bars[-1]["t"])
    r = B.replay(side, e, sl, t, bars[:hole] + bars[hole + 1:], bars[-1]["t"])
    if whole["closed"] and whole["t"] < bars[hole]["t"]:
        assert r == whole
    else:
        assert r["gap"] and not r["closed"]


@given(st.lists(series, min_size=1, max_size=4), st.integers(0, 16), st.integers(0, 16), st.booleans())
def test_b4_limits(ss, a, b, block):
    data = {f"S{k}USDT": x for k, x in enumerate(ss)}
    day = ss[0][160]["t"]
    keys = {("S0USDT", 20)} if block else set()
    got = B.signals(data, day, keys, {"LONG": a, "SHORT": b})
    assert a + sum(x["side"] == "LONG" for x in got) <= B.SIDE_MAX and b + sum(x["side"] == "SHORT" for x in got) <= B.SIDE_MAX
    ids = [(x["symbol"], x["n"]) for x in got]
    assert len(ids) == len(set(ids)) and not keys & set(ids)


@given(series, st.integers(30, 60), st.floats(0.05, 0.4))
def test_long_short_mirror(bars, k, dist):
    """가격을 뒤집으면 LONG 과 SHORT 가 같은 날 같은 거리에서 끝난다."""
    m = 2 * max(b["h"] for b in bars)
    flip = [{**b, "o": m - b["o"], "c": m - b["c"], "h": m - b["l"], "l": m - b["h"]} for b in bars]
    e, t, up = bars[k]["o"], bars[k]["t"], bars[-1]["t"]
    a, z = B.replay("LONG", e, e * (1 - dist), t, bars, up), B.replay("SHORT", m - e, m - e * (1 - dist), t, flip, up)
    if a["t"] == z["t"] and a["closed"] == z["closed"]:
        for f in ("stop", "best") + (("price",) if a["closed"] else ()):
            assert abs(a[f] - (m - z[f])) < 1e-6 * m
    else:                                                                    # 손절선에 딱 닿는 날의 소수점 차이만 허용
        d = min(x["t"] for x in (a, z) if x["closed"])
        r = B.replay("LONG", e, e * (1 - dist), t, bars, d)
        assert abs(next(b for b in bars if b["t"] == d)["l"] - r["stop"]) < 1e-6 * m


def seeded(k):
    r = random.Random(k)
    return walk([(r.gauss(0, 0.04), r.random() * 0.04) for _ in range(175)], qv=r.choice([8e6, 2e7, 9e7]))


small = st.integers(0, 10**9).map(seeded)                                    # 씨앗 하나로 만든 경로 (입력을 작게)
junk = st.sampled_from([float("nan"), float("inf"), 0.0, -1.0, 1e308])


@given(st.lists(small, min_size=2, max_size=6), junk, st.sampled_from(["o", "h", "l", "c", "qv"]), st.integers(0, 60), st.randoms(use_true_random=False))
def test_broken_values_drop_only_that_symbol_and_order_does_not_matter(ss, bad, key, back, rnd):
    data = {f"S{k}USDT": x for k, x in enumerate(ss)}
    day = ss[0][160]["t"]
    clean = B.signals({s: x for s, x in data.items() if s != "S0USDT"}, day, set(), {})
    if not (key == "qv" and bad == 0.0):
        broken = [dict(b) for b in ss[0]]
        broken[160 - back][key] = bad
        got = B.signals({**data, "S0USDT": broken}, day, set(), {})
        assert [(x["symbol"], x["n"], x["side"]) for x in got] == [(x["symbol"], x["n"], x["side"]) for x in clean]
    items = list(data.items())
    rnd.shuffle(items)
    assert B.signals(dict(items), day, set(), {}) == B.signals(data, day, set(), {})
