"""Fix 516 속성 — 관리 점수는 미래를 보지 않는다 · 유리 추가는 첫 조건 봉 · 점수 청산은 불리일 때만."""
from __future__ import annotations

from fractions import Fraction

from hypothesis import given, settings, strategies as st

from app.services import pump_flip_manage as G

H1 = G.H1
T0 = 1_796_400_000_000 // G.D1 * G.D1


@st.composite
def hourly(draw, n_min=60, n_max=200):
    n = draw(st.integers(n_min, n_max))
    rs = draw(st.lists(st.floats(0.9, 1.1, allow_nan=False), min_size=n, max_size=n))
    qv = draw(st.lists(st.floats(0, 1e6, allow_nan=False), min_size=n, max_size=n))
    out, c = [], 100.0
    for k, (r, q) in enumerate(zip(rs, qv)):
        o, c = c, c * r
        out.append({"t": T0 + k * H1, "o": o, "h": max(o, c) * 1.01, "l": min(o, c) * 0.99, "c": c, "qv": q})
    return out


@settings(max_examples=80, deadline=None)
@given(hourly(), st.sampled_from(["SHORT", "LONG"]), st.data())
def test_scores_causal_and_bounded(rows, side, data):
    e = data.draw(st.integers(0, len(rows) - 2))
    cut = data.draw(st.integers(e + 1, len(rows)))
    full = G.score_series(rows, rows[e]["t"], side, 105.0, 95.0)
    part = G.score_series(rows[:cut], rows[e]["t"], side, 105.0, 95.0)
    assert full[:len(part)] == part                                  # 뒤 봉이 있든 없든 앞 점수는 같다
    assert all(0 <= x["s"] <= 6 and x["s"] == sum(x["parts"]) for x in full)


@given(st.sampled_from(["SHORT", "LONG"]), st.floats(1e-4, 1e4), st.floats(0.01, 0.12), st.floats(0.05, 0.3),
       st.lists(st.floats(0.6, 1.4, allow_nan=False), max_size=40), st.integers(0, 45))
def test_fav_add_first_qualifying(side, entry, fav, tpp, rs, until_i):
    tp = entry * (1 - tpp) if side == "SHORT" else entry * (1 + tpp)
    cl = [((i + 1) * H1, entry * r) for i, r in enumerate(rs)]
    got = G.find_fav_add(side, entry, tp, cl, 0, until_i * H1, fav)

    def ok(c):
        lvl = Fraction(entry) * (1 - Fraction(fav) if side == "SHORT" else 1 + Fraction(fav))
        if abs(Fraction(c) - lvl) <= Fraction(1, 10**9) * lvl:
            return None                                              # 경계 띠는 예시 시험이 맡는다
        return (Fraction(c) < lvl and c > tp) if side == "SHORT" else (Fraction(c) > lvl and c < tp)
    window = [(t, c) for t, c in cl if 0 < t <= until_i * H1]
    if any(ok(c) is None for _, c in window):
        return
    want = next(((t, c) for t, c in window if ok(c)), None)
    assert got == want


@given(st.lists(st.tuples(st.floats(50, 150), st.integers(0, 6)), max_size=30), st.sampled_from(["SHORT", "LONG"]))
def test_first_cut_only_when_adverse(seq, side):
    ser = [{"t": T0 + (i + 1) * H1, "c": c, "s": s, "parts": []} for i, (c, s) in enumerate(seq)]
    x = G.first_cut(ser, side, 100.0, T0 + 10**9, 3)
    if x is not None:
        assert x["s"] >= 3 and G.adverse_pct(side, 100.0, x["c"]) >= 0
        assert all(not (y["s"] >= 3 and G.adverse_pct(side, 100.0, y["c"]) >= 0) for y in ser if y["t"] < x["t"])
