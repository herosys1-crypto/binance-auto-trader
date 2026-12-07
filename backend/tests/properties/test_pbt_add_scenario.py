"""Fix 519 속성 — 추가 계산기(add_scenario) 불변식.

불변식
  I1 추가 0 → 평단·수량·청산가·증거금 그대로
  I2 추가 금액이 늘수록 평단은 현재가 쪽으로 단조 이동하고 현재가를 넘지 않는다(LONG·SHORT)
  I3 방향: LONG 본전·TP1 > 평단 > 청산, SHORT 반대 · 청산 때 잃는 돈 = 기존 유효 증거금 + 추가
  I4 확률이 있으면 0 ≤ 낮음 ≤ 공식 ≤ 높음 ≤ 100
  I5 유효 증거금 ≤ 0 · 음수/NaN/inf 추가 → None
"""
from __future__ import annotations

import math

from hypothesis import assume, given, strategies as st

from app.services import position_risk as PR

price = st.floats(1e-5, 1e5, allow_nan=False, allow_infinity=False)
qty = st.floats(1e-6, 1e9, allow_nan=False, allow_infinity=False)
lev = st.integers(1, 125)
frac = st.floats(0.01, 0.95)
adds = st.lists(st.floats(0, 1e6, allow_nan=False), min_size=2, max_size=4)
side = st.sampled_from(["LONG", "SHORT"])


def _liq(sd, avg, f):
    return avg * (1 - f) if sd == "LONG" else avg * (1 + f)


@given(side, price, price, qty, lev, frac)
def test_i1_zero_add_identity(sd, px, avg, q, lv, f):
    liq = _liq(sd, avg, f)
    x = PR.add_scenario(sd, px, avg, q, liq, lv, 0.0)
    assume(x is not None)
    assert math.isclose(x["avg"], avg, rel_tol=1e-9) and math.isclose(x["qty"], q, rel_tol=1e-12)
    assert math.isclose(x["risk_margin"], round(abs(avg - liq) * q, 2), rel_tol=1e-6, abs_tol=0.011)


@given(side, price, price, qty, lev, frac, adds)
def test_i2_monotone_toward_px(sd, px, avg, q, lv, f, a):
    liq = _liq(sd, avg, f)
    out = [PR.add_scenario(sd, px, avg, q, liq, lv, v) for v in sorted(a)]
    assume(all(o is not None for o in out))
    avgs = [o["avg"] for o in out]
    tol = 1e-9 * max(px, avg)
    if px <= avg:
        assert all(b <= a_ + tol for a_, b in zip(avgs, avgs[1:])) and all(v >= px - tol for v in avgs)
    else:
        assert all(b >= a_ - tol for a_, b in zip(avgs, avgs[1:])) and all(v <= px + tol for v in avgs)


@given(side, price, price, qty, lev, frac, st.floats(0, 1e6), st.floats(1, 300))
def test_i3_i4_direction_and_prob_bounds(sd, px, avg, q, lv, f, add, tp):
    liq = _liq(sd, avg, f)
    x = PR.add_scenario(sd, px, avg, q, liq, lv, add, tp1_roi=tp)
    assume(x is not None)
    sg = 1 if sd == "LONG" else -1
    assert sg * (x["be"] - x["avg"]) > 0 and sg * (x["tp1"] - x["avg"]) > 0
    if x["liq"] is not None:
        assert sg * (x["avg"] - x["liq"]) > 0
    assert math.isclose(x["risk_margin"], round(abs(avg - liq) * q + add, 2), rel_tol=1e-6, abs_tol=0.011)
    for p in (x["p_be"], x["p_tp1"]):
        if p is not None:
            assert 0 <= p[1] <= p[0] <= p[2] <= 100


@given(side, price, price, qty, lev, st.floats(0, 2), st.sampled_from([-1.0, float("nan"), float("inf"), 100.0]))
def test_i5_invalid_none(sd, px, avg, q, lv, f, add):
    bad_liq = avg * (1 + f) if sd == "LONG" else avg * (1 - f)          # 청산가가 잘못된 쪽 = 증거금 ≤ 0
    assert PR.add_scenario(sd, px, avg, q, bad_liq, lv, 100.0) is None
    if add != 100.0:
        assert PR.add_scenario(sd, px, avg, q, _liq(sd, avg, 0.5), lv, add) is None
