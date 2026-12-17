"""Fix 566 종료 버튼 뒤 빠른 확정 — 잔량 0 확인 + 조건부 UPDATE 승리 때만 STOPPED, 그 밖엔 아무것도 안 바꿈."""
from decimal import Decimal
from types import SimpleNamespace

from app.services import stop_fast as SF


class DB:
    def __init__(self): self.added = []; self.commits = 0; self.rollbacks = 0
    def refresh(self, s): pass
    def add(self, x): self.added.append(x)
    def commit(self): self.commits += 1
    def rollback(self): self.rollbacks += 1


class Client:
    def __init__(self, seq, fail=False): self.seq = list(seq); self.calls = 0; self.cancels = 0; self.fail = fail
    def get_position_risk(self, symbol):
        self.calls += 1
        if self.fail: raise RuntimeError("down")
        return self.seq.pop(0)
    def cancel_all_orders(self, symbol): self.cancels += 1


def S(side="SHORT"):
    return SimpleNamespace(id=1, symbol="CLOUSDT", side=side, status="STOPPING", current_position_qty=Decimal("5"), stopped_at=None)


def claim_ok(db, s, now):
    s.status, s.current_position_qty, s.stopped_at = "STOPPED", Decimal("0"), now
    return True


claim_lost = lambda db, s, now: False
row = lambda side, amt: {"positionSide": side, "positionAmt": str(amt)}
nosleep = lambda s: None


def run(rows, st=None, claim=claim_ok, **kw):
    db, st, cl = DB(), st or S(), Client(rows, **kw)
    return SF.finalize_if_flat(db, cl, st, sleep=nosleep, clock=lambda: 0.0, claim=claim), db, st, cl


def test_flat_first_check_finalizes():
    ok, db, st, cl = run([[row("SHORT", 0), row("LONG", 3)]])
    assert ok and st.status == "STOPPED" and st.current_position_qty == 0 and st.stopped_at is not None
    assert cl.cancels == 1 and db.commits == 1 and db.added[0].event_type == SF.EVENT and cl.calls == 1


def test_own_side_open_keeps_stopping():
    ok, db, st, cl = run([[row("SHORT", "-2")]] * 3)
    assert not ok and st.status == "STOPPING" and db.commits == 0 and cl.cancels == 0 and cl.calls == 3


def test_flat_on_later_check():
    ok, *_ , cl = run([[row("SHORT", "-2")], [row("SHORT", 0)]])
    assert ok and cl.calls == 2


def test_oneway_both():
    assert run([[row("BOTH", 0)]], st=S("LONG"))[0]


def test_unknown_answers_change_nothing():   # 검토 지적 1
    for bad in ([], [row("LONG", 0)], [{"positionSide": "SHORT"}], [row("SHORT", "x?")], [row("SHORT", "NaN")], None, {"a": 1}):
        ok, db, st, cl = run([bad])
        assert not ok and st.status == "STOPPING" and db.commits == 0 and cl.cancels == 0, bad


def test_query_failure_changes_nothing():
    ok, db, st, _ = run([], fail=True)
    assert not ok and st.status == "STOPPING" and db.commits == 0


def test_lost_race_no_event_no_cancel():    # 검토 지적 2
    ok, db, st, cl = run([[row("SHORT", 0)]], claim=claim_lost)
    assert not ok and db.added == [] and db.commits == 0 and db.rollbacks == 1


def test_waits_follow_real_clock():         # 검토 지적 3 — 조회가 1초씩 걸려도 시작 시각은 0.5 · 1.5 · 3.0
    t = [0.0]; waits = []; starts = []
    class Slow(Client):
        def get_position_risk(self, symbol):
            starts.append(t[0]); t[0] += 1.0; return [row("SHORT", 1)]
    def sleep(x): waits.append(x); t[0] += x
    SF.finalize_if_flat(DB(), Slow([]), S(), sleep=sleep, clock=lambda: t[0], claim=claim_ok)
    assert starts == [0.5, 1.5, 3.0]


def test_enabled_setting():
    assert SF.enabled(None) and SF.enabled(lambda k: None) and SF.enabled(lambda k: "1")
    assert not SF.enabled(lambda k: "0") and not SF.enabled(lambda k: "off")


def test_unknown_direction_row_blocks():    # 검토 2회차 지적 1
    ok, db, st, cl = run([[row("SHORT", 0), {"positionAmt": "5"}]])
    assert not ok and st.status == "STOPPING" and db.commits == 0


def test_cancel_failure_keeps_stopping():   # 검토 2회차 지적 2 — 취소를 확인 못 하면 확정 안 함
    class Bad(Client):
        def cancel_all_orders(self, symbol): raise RuntimeError("x")
    db, st = DB(), S()
    assert SF.finalize_if_flat(db, Bad([[row("SHORT", 0)]]), st, sleep=nosleep, clock=lambda: 0.0, claim=claim_ok) is False
    assert st.status == "STOPPING" and db.commits == 0
