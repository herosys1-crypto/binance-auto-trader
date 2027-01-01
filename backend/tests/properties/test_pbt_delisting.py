"""Fix 612 불변식: 폐지 예정 종목은 열린 거래를 빠짐없이 한 번만, 마지막 봉 종가로만 닫고 새 거래를 남기지 않는다."""
from hypothesis import given, strategies as st

from app.services.delisting import WHY, leave

H = 3_600_000
PX = st.floats(.01, 100)
BAR = st.tuples(PX, PX, PX, PX).map(lambda q: {"o": q[1], "h": max(q), "l": min(q), "c": q[2]})


@given(st.lists(BAR, min_size=1, max_size=30), st.sets(st.integers(0, 29), max_size=4),
       st.lists(st.tuples(st.sampled_from("abcd"), st.integers(0, 32), st.sampled_from(["none", "close", "add"])), max_size=4, unique_by=lambda x: x[0]),
       st.lists(st.tuples(st.sampled_from("wxyz"), st.integers(0, 32)), max_size=3))
def test_d1_every_held_trade_closes_once_at_the_last_close_or_waits_for_a_hole(raw, holes, held, fresh):
    bars = [{"t": k * H, **b} for k, b in enumerate(raw) if k not in holes]
    upto = (len(raw) - 1) * H
    rows = [{"mode": m, "entry": 1.0, "entry_t": k * H} for m, k, _ in held]
    ev = [{"kind": kind, "mode": m, "entry_t": k * H} for m, k, kind in held if kind != "none"]
    ev += [{"kind": w, "mode": m, "entry_t": k * H} for m, k in fresh for w in ("open", "close")]
    kept, out = leave(rows, ev, bars, upto)
    assert all(e["kind"] != "open" and e["mode"] in "abcd" for e in kept)
    for m, k, kind in held:
        n = [e for e in kept + out if e["kind"] == "close" and (e["mode"], e["entry_t"]) == (m, k * H)]
        whole = k < len(raw) and not any(k <= q < len(raw) for q in holes)
        assert len(n) == (1 if kind == "close" or whole else 0)
    assert all(e["why"] == WHY and e["price"] == raw[-1]["c"] and e["end"] == upto + H for e in out)
