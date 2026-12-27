"""Fix 557 속성 시험 — 수량·위험 예산·청산가 · 청산 재생의 손익 하한.

불변식
 I1 size 가 ok 면: 손절가 체결 손실(수량×R + 단위 비용) ≤ 위험 예산 · 명목 ≥ 최소 주문 · 청산가 ≥ 손절가×(1+여유) · 증거금 ≤ 자본 · 수량 단위 배수.
 I2 size 가 ok 가 아니면 이유 문자열이 있다(예외 없음).
 I3 simulate 결과 손실은 증거금 + 수수료·슬리피지 합을 넘지 않는다(격리 증거금 이상 잃지 않음) · 익절 단계 수 ≤ 3 · 남은 수량 음수 없음."""
import math

import numpy as np
from hypothesis import assume, event, given, settings, strategies as st

from app.services.xds import config as XC, risk as XR

PX = st.floats(1e-4, 1e5, allow_nan=False, allow_infinity=False)


@settings(max_examples=400, deadline=None)
@given(PX, st.floats(1e-6, 3.0), st.floats(0.0, 0.02), st.floats(0.0, 0.002), st.integers(1, 100), st.sampled_from([0.0, 0.001, 1.0, 10.0]))
def test_size_invariants(entry, gap, slip, fee, lev, step):
    stop = entry * (1 + gap)
    cfg = XC.load({"risk": {"slippage": slip, "taker_fee": fee, "leverage": lev, "qty_step": step}})
    z = XR.size(entry, stop, cfg); R = cfg["risk"]
    if not z["ok"]:
        assert isinstance(z["why"], str) and z["why"]; return
    unit = entry * (2 * fee + 2 * slip)
    assert z["qty"] > 0 and z["qty"] * (stop - entry + unit) <= z["budget"] * (1 + 1e-9)
    assert z["notional"] >= R["min_notional"] and z["margin"] <= R["equity"] + 1e-9
    assert z["liq"] >= stop * (1 + R["liq_buffer"]) - 1e-9
    if step > 0:
        k = z["qty"] / step                                    # 몫이 크면(1e10 이상) 배정밀도 한 칸이 1e-6 보다 크다 → 두 칸까지 허용
        assert abs(k - round(k)) <= max(1e-6, 2 * math.ulp(k))


ROW = st.tuples(st.one_of(st.floats(0.97, 1.03), st.floats(0.97, 1.03), st.floats(0.97, 1.03), st.floats(0.5, 2.0)),   # 대부분 잔잔 + 가끔 갭
                st.floats(0.0, 0.05), st.floats(0.0, 0.05), st.floats(0.0, 1.0))


@settings(max_examples=300, deadline=None)
@given(st.lists(ROW, min_size=5, max_size=160), st.floats(0.02, 0.3), st.integers(1, 3), st.sampled_from([0.0, 0.01, 0.5]))
def test_simulate_loss_bounded_by_margin(rows, gap, lev, step):
    px = 100.0; bars = []
    for m, up, dn, cpos in rows:
        o = px * m; h = o * (1 + up); l = o * (1 - dn); c = l + (h - l) * cpos; bars.append([o, h, l, c, 1.0]); px = c
    bars += [[px, px, px, px, 1.0]] * 300
    t = np.arange(len(bars), dtype=np.int64) * 3_600_000 + 1_700_006_400_000
    cfg = XC.load({"risk": {"leverage": lev, "funding_default_daily": 0.0, "qty_step": step}})
    e0 = bars[0][0]
    r = XR.simulate(t, np.array(bars), 0, e0, e0 * (1 + gap), e0 * gap / 3, cfg)
    assume(r is not None and "pnl" in r)
    cost = r["qty"] * r["entry"] * 10 * (cfg["risk"]["taker_fee"] + cfg["risk"]["slippage"])
    margin = r["qty"] * r["entry"] / lev
    assert r["pnl"] >= -(margin + cost) - 1e-6 or not r["liquidated"] and r["pnl"] >= -(r["qty"] * (max(b[1] for b in bars) - r["entry"]) + cost) - 1e-6
    assert 0 <= r["tp_hits"] <= 3 and all(f[2] >= -1e-12 for f in r["fills"])
    assert r["rem_left"] >= -1e-9 and sum(f[2] for f in r["fills"]) <= r["qty"] * (1 + 1e-9)          # 남은 수량 음수 없음 · 청산 합 ≤ 진입
    if step > 0:
        assert all(abs(f[2] / step - round(f[2] / step)) < 1e-6 for f in r["fills"] if f[0].startswith("TP"))
    event(f"익절 {r['tp_hits']}단계 · {r['why']}")
    assert math.isfinite(r["pnl"])
