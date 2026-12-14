"""Fix 543 확인 진입 그림자 — 불변식 (수학검증 표준).
① 남은 수량 = 0.75^n, 손익 = 몫별 손익의 합(따로 계산한 값과 같음)  ② 손실은 손절가(갭이면 시가)보다 나쁠 수 없고 이익은 사다리 끝을 못 넘는다
③ 판정 뒤의 봉은 결과를 못 바꾸고, 나눠 봐도 같다  ④ 진입은 조건을 만족한 첫 봉의 다음 시가뿐  ⑤ 지표 합의는 미래 봉과 무관
"""
from __future__ import annotations

import random

from hypothesis import given, strategies as st

from app.services import pump_flip_confirm as C

H1, T0 = C.H1, 1_796_400_000_000 // (4 * C.H1) * 4 * C.H1
HITS: list[int] = []
step = st.tuples(st.floats(-0.12, 0.12), st.floats(0, 0.08), st.floats(0, 0.08), st.floats(-0.05, 0.05), st.floats(0, 1e6))
walks = lambda n: st.lists(step, min_size=1, max_size=n)   # noqa: E731


def bars(steps, px=100.0):
    out = []
    for i, (d, up, dn, gap, v) in enumerate(steps):
        o = px * (1 + gap); c = o * (1 + d)
        out.append({"t": T0 + i * H1, "o": o, "h": max(o, c) * (1 + up), "l": min(o, c) * (1 - dn), "c": c, "v": v, "done": True}); px = c
    return out


@given(walks(80), st.floats(0.05, 0.4), st.one_of(st.none(), st.floats(0.02, 0.3)))
def test_replay_accounting_and_bounds(steps, sl, tp):
    rows = bars(steps); slp = 100 * (1 + sl); tpa = None if tp is None else 100 * (1 - tp)
    z = C.replay(100.0, slp, T0, rows, tpa)
    assert 0 <= z["tp_n"] <= 20 and (tp is None or z["tp_n"] == 0)
    if z["status"] == "OPEN":
        assert all(x["h"] < slp for x in rows) and (tpa is None or all(x["l"] > tpa for x in rows))
        return
    last = next(x for x in rows if x["t"] + H1 == z["closed_ts"])
    q, total = 1.0, -0.2
    for k in range(z["tp_n"]):                                           # 따로 계산: 사다리 k 단계 가격 = 100 − (25+5k)/2
        px = 100 - (25 + 5 * k) / 2; total += q / 4 * ((100 - px) * 2 - 0.2 * px / 100); q *= 0.75
    assert abs(q - 0.75 ** z["tp_n"]) < 1e-12
    total += q * ((100 - z["exit_px"]) * 2 - 0.2 * z["exit_px"] / 100)
    assert abs(total - z["roi"]) < 1e-6
    worst = max(slp, last["o"])
    assert z["roi"] >= (100 - worst) * 2 - 0.2 - 0.2 * worst / 100 - 1e-6 and z["roi"] < 200
    if z["why"] == "손절":
        assert last["h"] >= slp and z["exit_px"] == max(last["o"], slp)
    if z["why"] == "익절":
        assert z["exit_px"] == tpa and last["l"] <= tpa and last["h"] < slp


@given(walks(80), st.floats(0.05, 0.92), st.floats(0.02, 0.3))
def test_replay_1x_is_half_of_2x_and_never_below_margin(steps, sl, tp):
    """Fix 546: 1배 = 같은 봉에서 같은 이유로 닫히고 손익은 2배의 절반 · 격리 증거금(−100%)보다 더 잃지 않는다."""
    rows = bars(steps); a = C.replay(100.0, 100 * (1 + sl), T0, rows, 100 * (1 - tp)); b = C.replay(100.0, 100 * (1 + sl), T0, rows, 100 * (1 - tp), 1, "청산직전")
    assert a["status"] == b["status"]
    if b["status"] == "OPEN":
        return
    assert (b["exit_px"], b["closed_ts"]) == (a["exit_px"], a["closed_ts"]) and b["why"] == {"손절": "청산직전"}.get(a["why"], a["why"])
    assert abs(b["roi"] - max(-100.0, a["roi"] / 2)) < 1e-6 and -100.0 <= b["roi"] <= tp * 100


@given(walks(60), walks(30), st.one_of(st.none(), st.floats(0.02, 0.3)))
def test_replay_ignores_future_and_is_stable(steps, other, tp):
    rows = bars(steps); tpa = None if tp is None else 100 * (1 - tp); z = C.replay(100.0, 125.0, T0, rows, tpa)
    if z["status"] == "CLOSED":
        n = (z["closed_ts"] - T0) // H1
        tail = [{**x, "t": T0 + (n + i) * H1} for i, x in enumerate(bars(other, 500.0))]
        assert C.replay(100.0, 125.0, T0, rows[:n] + tail, tpa) == z
        assert all(C.replay(100.0, 125.0, T0, rows[:i], tpa)["status"] == "OPEN" for i in range(n))


@given(walks(60), st.sampled_from([0.02, 0.03, 0.10]), st.integers(12, 60), st.lists(st.booleans(), min_size=60, max_size=60))
def test_entry_is_first_confirmed_next_open(steps, drop, wait, flags):
    rows = bars(steps); gate = {x["t"]: f for x, f in zip(rows, flags)}; r = C.find_entry(100.0, T0, rows, drop, wait, gate)
    ok = [i for i, x in enumerate(rows[:wait]) if x["c"] <= 100 * (1 - drop) * (1 + 1e-12) and gate[x["t"]]]
    if ok and ok[0] + 1 < len(rows):
        assert r == (rows[ok[0] + 1]["t"], rows[ok[0] + 1]["o"])
        assert all(C.find_entry(100.0, T0, rows[:i], drop, wait, gate) is None for i in range(ok[0] + 1))
    elif ok:
        assert r is None
    else:
        assert r == ("expired" if len(rows) >= wait else None)


@given(st.integers(0, 2**32), st.integers(0, 2**32), st.integers(120, 260), st.floats(-0.01, 0.004))
def test_indicator_gate_no_lookahead(seed, other, cut, drift):
    def rnd(sd, n):                                                      # 봉 300개는 시드로(입력이 크면 Hypothesis 가 거부)
        r = random.Random(sd)
        return [(max(-0.5, r.gauss(drift, 0.02)), r.random() * 0.02, r.random() * 0.02, 0.0, r.random() * 1e6) for _ in range(n)]
    rows = bars(rnd(seed, 300)); a = C.indicator_gate(rows)
    tail = [{**x, "t": T0 + (cut + i) * H1} for i, x in enumerate(bars(rnd(other, 60), 50.0))]
    b = C.indicator_gate(rows[:cut] + tail)
    assert all(a[x["t"]] == b[x["t"]] for x in rows[:cut]) and not any(a[x["t"]] for x in rows[:C.IND_MIN])
    HITS.append(sum(a.values()))


def test_indicator_gate_is_not_vacuous():
    assert not HITS or sum(HITS) > 0                                     # 참이 한 번도 안 나오면 위 시험은 빈 시험
