"""Fix 518 속성 — 포지션 위험 막대 확률."""
from __future__ import annotations

import math

from hypothesis import assume, given, strategies as st

from app.services import position_risk as PR

px_s = st.floats(1e-6, 1e5, allow_nan=False, allow_infinity=False)
frac = st.floats(0.005, 3.0, allow_nan=False)


@given(px_s, frac, st.floats(0.005, 0.95))
def test_bounds_and_formula(px, u, d):
    up, dn = px * (1 + u), px * (1 - d)
    r = PR.p_up_first(px, up, dn)
    assert r is not None
    f, lo, hi = r
    assert 0 <= lo <= hi <= 100 and lo <= f <= hi
    a, b = math.log(1 + u), math.log(1 / (1 - d))
    assert abs(f - round(b / (a + b) * 100, 1)) < 0.11


@given(px_s, frac, frac, st.floats(0.005, 0.95))
def test_closer_target_not_less_likely(px, u1, u2, d):
    assume(abs(u1 - u2) > 1e-6)
    lo_u, hi_u = sorted((u1, u2))
    f_near = PR.p_up_first(px, px * (1 + lo_u), px * (1 - d))[0]
    f_far = PR.p_up_first(px, px * (1 + hi_u), px * (1 - d))[0]
    assert f_near >= f_far


@given(st.sampled_from(["LONG", "SHORT"]), px_s, st.floats(0.01, 0.9), st.floats(0.01, 0.9))
def test_risk_sums_to_100_and_side_mirror(side, px, fd, ad):
    sgn = 1 if side == "LONG" else -1
    fav = px * (1 + sgn * fd)
    adv = px * (1 - sgn * ad)
    assume(fav > 0 and adv > 0)
    lv = [{"name": "f", "price": fav, "kind": "fav", "dist": (fav / px - 1) * 100},
          {"name": "a", "price": adv, "kind": "adv", "dist": (adv / px - 1) * 100}]
    r = PR.risk_for(side, px, lv)
    assert r is not None and abs(r["p_fav"] + r["p_adv"] - 100) < 0.11 and r["lo"] <= r["p_fav"] <= r["hi"]
    assert r["danger"] == ("위험" if r["p_adv"] >= 70 else ("주의" if r["p_adv"] >= 50 else "보통"))
