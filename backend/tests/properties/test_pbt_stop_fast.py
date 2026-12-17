"""Fix 566 불변식: STOPPED 로 바뀌었다면 반드시 그 방향 잔량 0 을 본 뒤다 · 잔량을 한 번도 0 으로 못 보면 상태·커밋 불변."""
from decimal import Decimal
from types import SimpleNamespace

from hypothesis import given, strategies as st

from app.services import stop_fast as SF

amt = st.one_of(st.just("0"), st.decimals(min_value=-1000, max_value=1000, places=3).map(str), st.just("bad"))
snap = st.lists(st.fixed_dictionaries({"positionSide": st.sampled_from(["LONG", "SHORT", "BOTH"]), "positionAmt": amt}), max_size=3)


@given(side=st.sampled_from(["LONG", "SHORT"]), snaps=st.lists(snap, min_size=3, max_size=3), refreshed=st.booleans())
def test_only_flat_finalizes(side, snaps, refreshed):
    seq = list(snaps)
    client = SimpleNamespace(get_position_risk=lambda symbol: seq.pop(0), cancel_all_orders=lambda symbol: None)
    db = SimpleNamespace(refresh=lambda s: None, add=lambda x: None, commits=[], commit=None, rollback=lambda: None)
    db.commit = lambda: db.commits.append(1)
    s = SimpleNamespace(id=1, symbol="X", side=side, status="STOPPING", current_position_qty=Decimal("1"), stopped_at=None)
    seen = []
    def lefts():
        for sn in snaps:
            l = SF.side_left(sn, side)
            seen.append(l)
            if l is None or l == 0:
                break
    lefts()
    def claim(db_, s_, now):
        if refreshed:
            s_.status, s_.current_position_qty = "STOPPED", Decimal("0")
        return refreshed
    ok = SF.finalize_if_flat(db, client, s, sleep=lambda x: None, clock=lambda: 0.0, claim=claim)
    expect = bool(seen) and seen[-1] == 0 and refreshed
    assert ok is expect
    if ok:
        assert s.status == "STOPPED" and s.current_position_qty == 0 and db.commits == [1]
    else:
        assert s.current_position_qty == Decimal("1") and db.commits == []
