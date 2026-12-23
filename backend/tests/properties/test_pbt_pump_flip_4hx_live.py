"""Fix 526 급등 정점 실주문 두 가족(4H · 4hx) 보유 불변식 (Hypothesis).

임의 순서의 「open」 사건을 두 가족에 섞어 넣고, 열린 것은 보유 목록에 넣고 임의로 닫는다(open_live 는 가짜 서비스로).
J1 한 종목은 두 가족 합쳐 한 인스턴스만 든다(헤지 모드에서 같은 종목·방향 = 거래소 포지션 하나).
J2 가족별 보유 종목 수 ≤ 그 가족 동시 상한 (다른 가족·서브계정 복제 행은 세지 않는다 — Fix 593).
J5 자리가 남고 그 종목을 안 들었으면 복제 행이 몇 개든 열린다.
J3 실주문 방향 밖(sides) 사건은 절대 열리지 않는다.
J4 준비 안 됨(ok=False) 이면 어떤 사건도 열리지 않는다.
"""
from datetime import datetime, timezone

import pytest

hyp = pytest.importorskip("hypothesis")
from hypothesis import given  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from app.services import pump_flip_live as L  # noqa: E402
from tests.test_fix501_pump_flip_live import FakeDB, FakeSI, _START_OK  # noqa: E402

NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)
SYMS = ["A", "B", "C", "D", "E"]
STEP = st.tuples(st.sampled_from(["pumpflip", "pumpflip4hx"]), st.sampled_from(SYMS), st.sampled_from(["SHORT", "LONG"]),
                 st.booleans(), st.integers(min_value=0, max_value=4), st.integers(min_value=0, max_value=3))


def _ev(side):
    return ({"type": "open", "side": "SHORT", "price": 100.0, "sl": 120.0, "tp": 87.5, "t": 1, "sig_t": 0} if side == "SHORT"
            else {"type": "open", "side": "LONG", "price": 100.0, "sl": 85.0, "tp": 125.0, "t": 1, "sig_t": 0})


@given(st.lists(STEP, min_size=1, max_size=40), st.integers(min_value=1, max_value=3), st.integers(min_value=1, max_value=3),
       st.sampled_from(["SHORT", "LONG", "BOTH"]), st.booleans())
def test_holdings_invariants(steps, cap4h, cap4x, sides4x, ready):
    held: list = []
    orig = L._mainnet_account_id
    L._mainnet_account_id = lambda db: 3
    try:
        for fam_key, sym, side, close_one, k, copies in steps:
            fam = L.LIVE_FAMS[fam_key]
            p = {"ok": ready, "why": "" if ready else "x", "margin": 100.0, "loss_limit": 50.0, "fam": fam.key,
                 "max_concurrent": cap4h if fam is L.FAM_4H else cap4x, "sides": "BOTH" if fam is L.FAM_4H else sides4x}

            class Svc:
                def __init__(self, db):
                    pass

                def create_strategy_instance(self, **kw):
                    return FakeSI(id=len(held) + 1, symbol=kw["symbol"], current_position_qty=None)

            mine = {x.symbol for x in held if x.entry_signal == fam.signal}
            free = ready and p["sides"] in ("BOTH", side) and sym not in {x.symbol for x in held} and len(mine) < p["max_concurrent"]
            ok, _why = L.open_live(FakeDB(), sym, _ev(side), p, svc_factory=Svc, active_fn=lambda db: list(held), now=NOW,
                                   price_now=100.0, exec_factory=_START_OK, fam=fam)
            assert ok == free                                                     # J5
            if ok:
                si = FakeSI(symbol=sym, entry_signal=fam.signal, copy_parent_id=None)
                assert ready                                                      # J4
                assert p["sides"] in ("BOTH", side)                               # J3
                held.append(si)
                held.extend(FakeSI(symbol=sym, entry_signal=fam.signal, copy_parent_id=1) for _ in range(copies))
            syms = [x.symbol for x in held if x.copy_parent_id is None]
            assert len(syms) == len(set(syms))                                    # J1
            for f in L.LIVE_FAMS.values():                                        # J2
                cap = cap4h if f is L.FAM_4H else cap4x
                assert len({x.symbol for x in held if x.entry_signal == f.signal}) <= cap
            if close_one and held:
                held.pop(k % len(held))
    finally:
        L._mainnet_account_id = orig
