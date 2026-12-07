"""Fix 520 속성 — 그림자 트레일링 advance 불변식.

  T1 덩어리 불변: 봉을 어디서 나눠 차례로 넣어도 한 번에 넣은 결과와 같다
  T2 닫힌 뒤 불변: out 이 정해지면 더 넣어도 그대로
  T3 범위: LONG out ≤ 마지막 고점, 갭이 아니면 out = 고점×(1−w) ≥ 시작 고점×(1−w) · SHORT 대칭
"""
from __future__ import annotations

from hypothesis import given, strategies as st

from app.workers.trail_wide_shadow_worker import advance


@st.composite
def bars(draw):
    n = draw(st.integers(0, 40))
    p = draw(st.floats(1, 1000))
    out = []
    for i in range(n):
        o = p
        c = p * draw(st.floats(0.8, 1.25))
        h = max(o, c) * draw(st.floats(1, 1.1))
        lo = min(o, c) * draw(st.floats(0.9, 1))
        out.append({"t": i, "o": o, "h": h, "l": lo, "c": c})
        p = c
    return out


@given(bars(), st.integers(0, 40), st.sampled_from([1, -1]), st.floats(0.01, 0.5), st.floats(0.5, 2))
def test_t1_t2_chunk_and_frozen(bs, k, sg, w, m):
    pk0 = (bs[0]["o"] if bs else 100) * m
    v0 = {"pk": pk0, "out": None, "out_t": None}
    whole = advance(v0, bs, sg, w)
    parts = advance(advance(v0, bs[:k], sg, w), bs[k:], sg, w)
    assert whole == parts
    if whole["out"] is not None:
        assert advance(whole, bs, sg, w) == whole


@given(bars(), st.sampled_from([1, -1]), st.floats(0.01, 0.5), st.floats(0.5, 2))
def test_t3_bounds(bs, sg, w, m):
    pk0 = (bs[0]["o"] if bs else 100) * m
    v = advance({"pk": pk0, "out": None, "out_t": None}, bs, sg, w)
    assert sg * (v["pk"] - pk0) >= 0                           # 고점은 유리한 쪽으로만 움직인다
    if v["out"] is not None:
        b = next(x for x in bs if x["t"] == v["out_t"])
        stop = v["pk"] * (1 - sg * w)
        assert v["out"] == (min(stop, b["o"]) if sg > 0 else max(stop, b["o"]))
        assert sg * (stop - pk0 * (1 - sg * w)) >= -1e-9
