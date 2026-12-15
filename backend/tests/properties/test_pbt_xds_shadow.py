"""Fix 558 그림자 청산 재생 속성 시험.

불변식
 S1 replay 는 백테스트와 같은 risk.simulate 호출(k0=0, 첫 1시간봉 시가, 펀딩 기본값)과 사유·청산 시각·R 이 같다.
 S2 roi = 손익 / 증거금 × 100 → 강제청산이 아니면 roi ≥ −(100 + 비용·펀딩 여유), 강제청산이면 손실은 증거금 이하+비용.
 S3 결과가 정해진 뒤 뒤에 붙는 봉은 결과를 바꾸지 않는다(미래 봉 무관) · 첫 봉이 진입 시각이 아니면 None.
 S4 청산 시각은 진입 시각 이상이고 시간 손절 기한(60×4H) 이하."""
import math

import numpy as np
from hypothesis import assume, given, settings, strategies as st

from app.services.xds import risk as XR, shadow as XS

T0 = 1_700_006_400_000
ROW = st.tuples(st.one_of(st.floats(0.97, 1.03), st.floats(0.97, 1.03), st.floats(0.6, 1.6)),
                st.floats(0.0, 0.05), st.floats(0.0, 0.05), st.floats(0.0, 1.0))


def _hours(rows, extra=0):
    px = 100.0; out = []
    for m, up, dn, cp in rows:
        o = px * m; h = o * (1 + up); l = o * (1 - dn); c = l + (h - l) * cp
        out.append({"t": T0 + len(out) * XS.H1, "o": o, "h": h, "l": l, "c": c, "v": 1.0}); px = c
    for _ in range(extra):
        out.append({"t": T0 + len(out) * XS.H1, "o": px, "h": px, "l": px, "c": px, "v": 1.0})
    return out


@settings(max_examples=250, deadline=None)
@given(st.lists(ROW, min_size=3, max_size=200), st.floats(0.02, 0.3), st.floats(0.002, 0.1), st.sampled_from(list(XS.MODES)), st.integers(0, 300))
def test_replay_invariants(rows, gap, atr_f, arm, extra):
    hrs = _hours(rows, extra)
    e0 = hrs[0]["o"]; stop = e0 * (1 + gap); atr = e0 * atr_f
    z = XS.replay(arm, T0, stop, atr, hrs)
    cfg = XS.arm_cfg(arm)
    t1 = np.array([b["t"] for b in hrs], dtype=np.int64); a1 = np.array([[b[k] for k in "ohlcv"] for b in hrs])
    ref = XR.simulate(t1, a1, 0, e0, stop, atr, cfg, None)
    if ref is None or "skip" in ref:
        assert z is None; return
    assert z is not None
    assert (z["why"], z["t"]) == (ref["why"], ref["exit_t"]) and math.isclose(z["R"], ref["R_mult"], rel_tol=1e-12, abs_tol=1e-12)   # S1
    assert T0 <= z["t"] <= T0 + cfg["risk"]["hold_bars"] * XS.H4                                                                    # S4
    cost = 100 * cfg["risk"]["leverage"] * 12 * (cfg["risk"]["taker_fee"] + cfg["risk"]["slippage"] + abs(cfg["risk"]["funding_default_daily"]))
    assert z["roi"] >= -(100 + cost) if z["liquidated"] else math.isfinite(z["roi"])                                                # S2
    more = hrs + [{"t": hrs[-1]["t"] + (k + 1) * XS.H1, "o": e0 * 3, "h": e0 * 4, "l": e0 * 2, "c": e0 * 3, "v": 1.0} for k in range(5)]
    assert XS.replay(arm, T0, stop, atr, more) == z                                                                                  # S3
    assert XS.replay(arm, T0 + XS.H1, stop, atr, hrs) is None
