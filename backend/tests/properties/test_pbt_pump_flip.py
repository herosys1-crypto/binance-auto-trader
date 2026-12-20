"""D-148 급등 정점 SHORT · 돌파 LONG 불변식 (Hypothesis).

I1 지표는 인과적: indicators(bars[:n]) == indicators(bars)[:n] (미래 봉이 과거 값을 바꾸지 않는다).
I2 판정은 마지막 봉까지만 본다: on_4h_close(st, b[:i+1]) 결과는 i 뒤 봉과 무관.
I3 손실 상한: 시가 갭이 없으면 청산 ROI ≥ SHORT −(25%×2)−수수료 · LONG −(15%×2)−수수료 (갭은 시가 체결 — 따로 단위 시험).
I3b 갭 체결: 시가가 손절선 너머에서 열리면 체결가 = 시가(SHORT max · LONG min) 이고 ROI 는 그 체결가 공식과 같다 —
    손실이 상한을 넘을 수 있음을 숨기지 않는다(기록이 낙관적이지 않음).
I4 한 종목 한 포지션: SHORT/LONG 상태에서 on_4h_close 는 새 open 을 내지 않는다.
I5 멱등: 워커가 같은 봉 자료로 한 번 더 돌면 사건이 없고 상태도 그대로다(재처리·재시작 안전).
I5b 진입 회차도 멱등(Fix 567): 한 회차에 새로 진입해도 진입 뒤 마감된 15분봉을 같은 회차에 다 본다 — 두 번째 회차는 할 일이 없다.
"""
import pytest

hyp = pytest.importorskip("hypothesis")
from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from app.services import pump_flip as PF  # noqa: E402

H4 = 4 * 3_600_000
STEP = st.floats(min_value=0.7, max_value=1.4, allow_nan=False, allow_infinity=False)


def _bars(steps):
    out, px = [], 1.0
    for i, s in enumerate(steps):
        o, c = px, max(1e-6, px * s)
        out.append({"t": i * H4, "o": o, "h": max(o, c) * 1.01, "l": min(o, c) * 0.99, "c": c})
        px = c
    return out


@settings(max_examples=60, deadline=None)
@given(st.lists(STEP, min_size=50, max_size=90), st.integers(min_value=1, max_value=49))
def test_i1_indicators_causal(steps, n):
    b = _bars(steps)
    full = PF.indicators(b)
    part = PF.indicators(b[:n])
    for x, y in zip(part, full[:n]):
        for k in ("rsi6", "mb", "up", "dn", "hist"):
            assert (x[k] is None and y[k] is None) or abs(x[k] - y[k]) <= 1e-9 * max(1.0, abs(y[k]))


@settings(max_examples=60, deadline=None)
@given(st.lists(STEP, min_size=60, max_size=80), st.lists(STEP, min_size=1, max_size=10), st.lists(STEP, min_size=1, max_size=10))
def test_i2_no_lookahead(base, fut_a, fut_b):
    a, b = _bars(base + fut_a), _bars(base + fut_b)
    i = len(base) - 1
    ia, ib = PF.indicators(a)[:i + 1], PF.indicators(b)[:i + 1]
    s0 = {"mode": "WATCH", "sig_t": 0, "last_sig_t": 0, "hi7": 2.0, "peak": 2.0, "bars": 1, "prior": False}
    for s in (PF.new_state(), s0):
        assert PF.on_4h_close(dict(s), ia, PF.Params()) == PF.on_4h_close(dict(s), ib, PF.Params())


PRICE = st.floats(min_value=0.01, max_value=1000, allow_nan=False, allow_infinity=False)


@settings(max_examples=200, deadline=None)
@given(PRICE, st.lists(st.tuples(st.floats(0.5, 2.0), st.floats(0.5, 2.0)), min_size=1, max_size=50),
       st.sampled_from(["SHORT", "LONG"]))
def test_i3_loss_bound(entry, path, side):
    p = PF.Params()
    if side == "SHORT":
        state = {"mode": "SHORT", "entry": entry, "entry_t": 0, "sl": entry * 1.25, "tp": entry * 0.875}
        floor = -(p.short_max_sl * 100 * p.leverage) - PF.FEE_ROUND_TRIP_PCT * p.leverage
    else:
        state = {"mode": "LONG", "entry": entry, "entry_t": 0, "sl": entry * 0.85, "tp": entry * 1.25}
        floor = -(p.long_sl * 100 * p.leverage) - PF.FEE_ROUND_TRIP_PCT * p.leverage
    for k, (a, b) in enumerate(path):
        hi, lo = entry * max(a, b), entry * min(a, b)
        state, ev = PF.on_15m_bar(state, {"t": k * 900_000, "o": entry, "h": hi, "l": lo, "c": (hi + lo) / 2}, p)
        for e in ev:
            assert e["roi"] >= floor - 1e-6
        if state["mode"] == "IDLE":
            break


@settings(max_examples=60, deadline=None)
@given(st.lists(STEP, min_size=60, max_size=90), st.sampled_from(["SHORT", "LONG"]))
def test_i4_one_position(steps, side):
    b = PF.indicators(_bars(steps))
    s = {"mode": side, "entry": 1.0, "entry_t": 0, "sl": 2.0 if side == "SHORT" else 0.5, "tp": 0.5 if side == "SHORT" else 2.0,
         "sig_t": 0, "last_sig_t": 0}
    for i in range(43, len(b)):
        s2, ev = PF.on_4h_close(dict(s), b[:i + 1], PF.Params())
        assert not [e for e in ev if e["type"] == "open"]
        assert s2["mode"] == side


@settings(max_examples=200, deadline=None)
@given(PRICE, st.floats(0.5, 3.0), st.floats(0.0, 0.5), st.sampled_from(["SHORT", "LONG"]))
def test_i3b_gap_fill_at_open(entry, open_ratio, wick, side):
    p = PF.Params()
    if side == "SHORT":
        sl, tp = entry * 1.25, entry * 0.875
    else:
        sl, tp = entry * 0.85, entry * 1.25
    state = {"mode": side, "entry": entry, "entry_t": 0, "sl": sl, "tp": tp}
    o = entry * open_ratio
    bar = {"t": 0, "o": o, "h": o * (1 + wick), "l": o * (1 - wick), "c": o}
    _, ev = PF.on_15m_bar(state, bar, p)
    stop_hit = (bar["h"] >= sl) if side == "SHORT" else (bar["l"] <= sl)
    if stop_hit:
        fill = max(o, sl) if side == "SHORT" else min(o, sl)
        assert ev[0]["why"] == "손절" and ev[0]["price"] == fill
        assert abs(ev[0]["roi"] - PF.roi_pct(side, entry, fill, p.leverage)) < 1e-9
        gap = (o > sl) if side == "SHORT" else (o < sl)
        assert gap or ev[0]["roi"] >= (-(p.short_max_sl if side == "SHORT" else p.long_sl) * 100 * p.leverage
                                       - PF.FEE_ROUND_TRIP_PCT * p.leverage - 1e-6)


@settings(max_examples=40, deadline=None)
@given(st.lists(STEP, min_size=60, max_size=90), st.integers(min_value=0, max_value=20))
def test_i5_worker_idempotent(steps, extra):
    from app.workers import pump_flip_worker as W
    bars = _bars(steps)
    t0 = 1_760_000_000_000 // H4 * H4
    for i, b in enumerate(bars):
        b["t"] = t0 + i * H4
    rows = [[b["t"], b["o"], b["h"], b["l"], b["c"], 0, b["t"] + H4 - 1, 0] for b in bars]
    rows.append([bars[-1]["t"] + H4] + [bars[-1]["c"]] * 4 + [0, 0, 0])      # 진행 중 봉 — 있어야 마지막 마감 봉이 확정(Fix 582)
    rows15 = []
    for k in range(extra):
        t = bars[-1]["t"] + H4 + k * 900_000
        c = bars[-1]["c"]
        rows15.append([t, c, c * 1.01, c * 0.99, c, 0, t + 899_999, 0])
    now = bars[-1]["t"] + H4 + max(1, extra) * 900_000 + 60_000
    fetch = lambda s, iv, n, start=None: rows if iv == "4h" else [r for r in rows15 if start is None or r[0] >= start]
    st1, _ = W.process_symbol("XUSDT", {}, fetch, now, PF.Params())
    st2, ev2 = W.process_symbol("XUSDT", dict(st1), fetch, now, PF.Params())
    assert ev2 == [] and st2 == st1
    assert st1["last4"] == bars[-1]["t"] or extra >= 16             # 판정을 실제로 했다(안 하면 이 시험은 저절로 통과한다)


H15 = 900_000
BAR15 = st.tuples(st.floats(0.85, 1.15), st.floats(0.85, 1.15))


@settings(max_examples=200, deadline=None)
@given(st.lists(BAR15, min_size=0, max_size=15), st.sampled_from(["SHORT", "LONG"]))   # 16개면 다음 4H 마감을 넘는다
def test_i5b_worker_idempotent_on_open_run(path, side):
    """I5 는 무작위 봉에서 진입이 드물어(≈1/2,000) 진입 회차를 거의 안 본다 — 판정을 진입 강제로 바꿔 그 갈래만 본다."""
    from unittest import mock
    from app.workers import pump_flip_worker as W
    t0 = 1_760_000_000_000 // H4 * H4
    rows = [[t0 + i * H4, 1.0, 1.01, 0.99, 1.0, 0, t0 + (i + 1) * H4 - 1, 0] for i in range(61)]      # 61번째 = 진행 중 봉 — 있어야 마지막 마감 봉이 확정(Fix 582)
    close_t = t0 + 60 * H4
    rows15 = [[close_t + k * H15, 1.0, max(1.0, a, b), min(1.0, a, b), b, 0, close_t + (k + 1) * H15 - 1, 0]
              for k, (a, b) in enumerate(path)]
    now = close_t + len(path) * H15 + 60_000
    rows15.append([now - 60_000, 1.0, 1.0, 1.0, 1.0, 0, now - 60_000 + H15 - 1, 0])      # 진행 중 봉 — 있어야 다 온 응답(Fix 579)

    def forced(state, b, p, tf_ms=H4):
        if state.get("mode") in ("SHORT", "LONG"):
            return dict(state), []
        e = b[-1]["c"]
        s = {"mode": side, "entry": e, "entry_t": b[-1]["t"] + tf_ms, "sig_t": b[-1]["t"], "last_sig_t": b[-1]["t"],
             "sl": e * (1.1 if side == "SHORT" else 0.9), "tp": e * (0.9 if side == "SHORT" else 1.1)}
        return s, [{"type": "open", "side": side, "price": e, "t": s["entry_t"], "sl": s["sl"], "tp": s["tp"]}]

    fetch = lambda s, iv, n, start=None: rows if iv == "4h" else [r for r in rows15 if start is None or r[0] >= start]
    with mock.patch.object(PF, "on_4h_close", forced):
        st1, ev1 = W.process_symbol("XUSDT", {}, fetch, now, PF.Params())
        st2, ev2 = W.process_symbol("XUSDT", dict(st1), fetch, now, PF.Params())
    assert ev1 and ev1[0]["type"] == "open"
    assert ev2 == [] and st2 == st1
    if path:
        assert st1["last15"] == close_t + (len(path) - 1) * H15      # 마감된 15분봉 끝까지 봤다
