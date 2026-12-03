"""Fix 508 start_or_stop 불변식 (Hypothesis · 임의 장애 주입).

S1 예외를 밖으로 던지지 않는다 · 결과는 started / unconfirmed / stopped 셋 중 하나.
S2 started ⟺ start_stage1 이 성공.
S3 stopped ⟹ 주문 기록 0 (조회 성공) ∧ 거래소 같은 방향 포지션 0 (조회 성공) ∧ 포지션 수량 0 ∧ 멈춤 저장 성공
   — 살아 있을지 모르는 포지션의 인스턴스를 멈춤·보관으로 숨기지 않는다.
S4 unconfirmed ⟹ 인스턴스 상태는 STOPPED 가 아니다.
"""
from types import SimpleNamespace as NS

import pytest

hyp = pytest.importorskip("hypothesis")
from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from app.services import auto_entry_start as A  # noqa: E402

FAULT = st.sampled_from(["ok", "raise"])


class DB:
    def __init__(self, f):
        self.f = f

    def _maybe(self, k):
        if self.f[k] == "raise":
            raise RuntimeError(k)

    def rollback(self):
        self._maybe("rollback")

    def refresh(self, x):
        self._maybe("refresh")

    def commit(self):
        self._maybe("commit")

    def execute(self, *a, **k):
        self._maybe("count")
        return NS(scalar=lambda: self.f["orders"])


@settings(max_examples=400, deadline=None)
@given(start_ok=st.booleans(), build_ok=st.booleans(), orders=st.integers(0, 2), pos=st.sampled_from(["none", "same", "other", "raise"]),
       qty=st.sampled_from([None, 0, 5]), rollback=FAULT, refresh=FAULT, commit=FAULT, count=FAULT)
def test_start_or_stop_invariants(start_ok, build_ok, orders, pos, qty, rollback, refresh, commit, count):
    f = {"rollback": rollback, "refresh": refresh, "commit": commit, "count": count, "orders": orders}
    db = DB(f)
    si = NS(id=1, symbol="XUSDT", side="LONG", current_position_qty=qty, status="WAITING")
    rows = {"none": [], "same": [{"symbol": "XUSDT", "positionSide": "LONG", "positionAmt": "3"}],
            "other": [{"symbol": "XUSDT", "positionSide": "SHORT", "positionAmt": "-3"}]}

    def risk(symbol):
        if pos == "raise":
            raise RuntimeError("418")
        return rows[pos]

    def start(sid, force_market=False):
        assert force_market is True
        if not start_ok:
            raise TimeoutError("read timeout")

    def factory(db_, acc):
        if not build_ok:
            raise ValueError("계정")
        return NS(start_stage1=start, client=NS(get_position_risk=risk))

    res, _why = A.start_or_stop(db, si, 1, code="X_FAILED", exec_factory=factory)       # S1: 여기까지 예외 없음
    assert res in ("started", "unconfirmed", "stopped")
    assert (res == "started") == (build_ok and start_ok)                                 # S2
    if res == "stopped":                                                                 # S3
        assert count == "ok" and orders == 0
        assert (not build_ok) or pos in ("none", "other")
        assert not qty and refresh == "ok" and commit == "ok" and si.status == "STOPPED"
    if res == "unconfirmed":                                                             # S4
        assert si.status != "STOPPED" or commit == "raise"
