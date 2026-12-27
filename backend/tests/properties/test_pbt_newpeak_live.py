"""Fix 599 불변식 — 실주문 다음 단계 판정이 그림자 replay 와 같다."""
import os
import random
from contextlib import contextmanager

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

from app.services import newpeak_ladder as L
from app.services import newpeak_live as N
from tests import test_fix599_newpeak_live as F

T0 = 1_700_006_400_000 // L.H4 * L.H4


def walk(seed: int, n: int) -> list[dict]:
    g, p, out = random.Random(seed), 100.0, []
    vol, dr = g.choice([.01, .03, .05]), g.choice([-.002, 0, .004])
    for i in range(n):
        o, p = p, max(p * (1 + g.gauss(dr, vol)), 1e-3)
        out.append({"t": T0 - L.H4 + i * L.H1, "o": o, "h": max(o, p) * (1 + abs(g.gauss(0, vol / 2))), "l": min(o, p) * (1 - min(.5, abs(g.gauss(0, vol / 2)))), "c": p, "qv": 1e6})
    return out


def to4(b: list[dict]) -> list[dict]:
    return [{"t": q[0]["t"], "o": q[0]["o"], "h": max(x["h"] for x in q), "l": min(x["l"] for x in q), "c": q[3]["c"]} for i in range(0, len(b) - 3, 4) if (q := b[i:i + 4])]


@settings(deadline=None)
@given(st.integers(0, 10**9), st.integers(10, 120))
def test_n1_n2_next_signal_matches_the_shadow_replay(seed, bars):
    b = walk(seed, bars * 4 + 1)
    r = L.replay(T0, 104.0, b)
    four = to4(b)
    ref = 104.0
    for i, leg in enumerate(r["legs"][:3]):
        nxt = r["legs"][i + 1]["entry_t"] if i + 1 < len(r["legs"]) else None
        stop = nxt or r["over_t"] or four[-1]["t"] + L.H4
        for k in range(leg["entry_t"] // L.H4 + 1, stop // L.H4 + 1):                       # 매 4시간봉 마감마다 실주문 워커가 보는 것
            s = N.next_signal([x for x in four if x["t"] + L.H4 <= k * L.H4], leg["entry_t"], ref, leg["entry"])
            assert s["go"] == (nxt is not None and k * L.H4 == nxt)
            if s["go"]:
                assert s["ref"] > ref and s["price"] >= leg["entry"]
                ref = s["ref"]


@given(st.floats(-1e5, 1e5), st.floats(0, 1e5), st.floats(1, 1e5))
def test_n3_take_profit_width(realized, more, notional):
    """20~60% · 많이 잃을수록 넓다 · 60% 에 막히지 않으면 잃은 돈 + 수수료 + 든 돈 10% 를 번다."""
    a, b = N.tp_pct(realized, notional), N.tp_pct(realized - more, notional)
    assert 20 - 1e-9 <= a <= b <= 60 + 1e-9
    if a < 60 - 1e-9:
        assert a / 100 * notional >= -realized + notional * (L.FEE + 0.10) - 1e-6 * notional


@given(st.sampled_from([0.0, -1.0, float("nan")]))
def test_n3_bad_notional_is_refused(n):
    with pytest.raises(ValueError):
        N.tp_pct(0, n)


@given(st.floats(1e-6, 1e5), st.floats(0, 500), st.floats(1e-7, 1e6))
def test_n2_entry_price_is_never_below_what_was_set(sig, up, px):
    t = N.trigger_for(sig, up)
    assert (t >= sig if up > 0 else t < sig)
    if N.reached(px, t):
        assert t <= px <= t * 1.2
    assert not N.reached(None, t) and not N.reached(float("nan"), t)


@settings(deadline=None)
@given(st.integers(1, L.H4 - 1), st.floats(100, 200), st.floats(100, 200))
def test_n1_high_before_entry_never_makes_a_signal(off, bar_high, after):
    hi = max(bar_high, 112.0)
    bars = [{"t": T0 - L.H4, "o": 110.0, "h": 113.0, "l": 108.0, "c": 112.0}, {"t": T0, "o": 112.0, "h": hi, "l": 107.0, "c": 108.5}]
    s = N.next_signal(bars, T0 + off, 110.0, 108.0, min(after, hi))
    assert s["go"] == (min(after, hi) > 110.0)


@settings(deadline=None)
@given(st.integers(0, 10**9), st.integers(10, 80), st.floats(0, 60), st.floats(50, 150))
def test_n2_gap_only_removes_signals_below_the_floor(seed, bars, gap, entry):
    """간격은 신호를 더하지 않고, 앞 진입가 × (1 + 간격) 아래의 것만 정확히 뺀다."""
    four = to4(walk(seed, bars * 4))
    for k in range(3, len(four)):
        a, b = N.next_signal(four[:k], T0, 104.0, entry), N.next_signal(four[:k], T0, 104.0, entry, gap=gap)
        assert b["go"] == (a["go"] and a["price"] >= entry * (1 + gap / 100)) and b["anchor"] == a["anchor"]


class Crash(BaseException):
    pass


class LadderMachine(RuleBasedStateMachine):
    """워커·화면·청산·끊김·죽음이 아무 순서로 겹쳐도 지켜야 하는 돈 규칙."""

    def __init__(self):
        super().__init__()
        import app.core.redis_lock as RL
        import app.services.auto_entry_start as aes
        from app.models.strategy_template import StrategyTemplate
        self.mp = pytest.MonkeyPatch()
        e = self.e = F.make_env(self.mp, [m.__table__ for m in (F.Row, F.Sh, F.RiskEvent, F.SI, F.SystemSetting, StrategyTemplate)])
        n = iter(range(10**9))
        self.mp.setattr(RL, "time", F.NS(time=lambda: next(n), sleep=lambda s: None))
        self.bad, self.orders, self.ended, self.on, self.mid, self.crash, self.late = [], [], set(), True, None, None, None
        e.put(**{**F.ON, "npl_max_concurrent": "2", "npl_gap_3": "20"})
        self.mp.setattr(F.LW.Ctx, "high_after", lambda s, sym, t: 0.0)
        start, ex = aes.start_or_stop, aes._exec_for(None, 1)

        def go(db, si, acc, *, code):
            m = si.entry_signal_meta
            self.order(si.symbol, m["sig_t"], m["stage"], real=e.start != "stopped")
            if self.crash == "before":
                raise Crash
            out = start(db, si, acc, code=code)
            e.book[si.id] = e.pos
            if self.crash:
                raise Crash
            return out

        class Ex:
            def __init__(s):
                s.client = F.NS(get_position_risk=self.risk)

            def add_position_now(s, iid, **kw):
                with e.S() as db:
                    r = [x for x in e.rows() if x.status == "SENT" and x.instance_id == iid]
                    if len(r) != 1:
                        self.bad.append(("보냄 표시 없이 주문", iid))
                    sym = db.get(F.SI, iid).symbol
                self.order(sym, int(r[0].signal_ts), r[0].stage, real=not isinstance(e.add_err, ValueError))
                e.pos = e.book[iid]
                try:
                    ex.add_position_now(iid, **kw)
                except TimeoutError:
                    self.late = (iid, kw["amount_usdt"])
                    raise
                finally:
                    e.book[iid] = e.pos
                if self.crash:
                    raise Crash
        e.book = {}
        self.mp.setattr(aes, "start_or_stop", go)
        self.mp.setattr(aes, "_exec_for", lambda db, a: Ex())
        from app.api.v1 import newpeak_live as A
        real, self.race = A._cycle, False

        @contextmanager
        def raced(db, payload):
            """화면이 행을 읽은 바로 뒤, 쓰기 전에 워커가 한 번 돈다."""
            with real(db, payload) as rows:
                [(r.id, r.status, r.symbol, r.signal_ts, r.stage, r.ref, r.entry_ts, r.entry_price, r.signal_price, r.trigger_price) for r in rows]
                if self.race:
                    self.race = False
                    db.expire_on_commit = False
                    self.quiet()
                yield rows
        self.mp.setattr(A, "_cycle", raced)

    def risk(self, symbol):
        with self.e.S() as db:
            i = db.execute(F.select(F.SI.id).where(F.SI.symbol == symbol, F.SI.status == "STAGE1_OPEN")).scalar()
        q = self.e.book.get(i)
        return [{"symbol": symbol, "positionSide": "SHORT", "positionAmt": str(-q[0]), "entryPrice": str(q[1]), "liquidationPrice": "0"}] if q else []

    def order(self, sym, ts, stage, real):
        """거래소에 주문이 나가는 순간 — 모든 돈 규칙을 여기서 본다."""
        cyc = [r for r in self.e.rows() if (r.symbol, int(r.signal_ts)) == (sym, ts)]
        for ok, why in ((self.on and self.e.loss > -5000, "꺼짐·손실 한도인데 새 돈"), ((sym, ts, stage) not in self.orders, "같은 단계 두 번"),
                        ((sym, ts) not in self.ended, "멈춘 순환에 새 돈"), (not any(r.status == "UNKNOWN" for r in cyc), "결과를 모르는데 새 돈"),
                        (stage == 1 or (sym, ts, stage - 1) in self.orders, "단계를 건너뜀")):
            if not ok:
                self.bad.append((why, sym, ts, stage))      # 워커가 예외를 삼키므로 따로 적고 불변식에서 본다
        if stage == 3 and not next(r for r in cyc if r.stage == 3).edited:
            if self.e.px < float(next(r for r in cyc if r.stage == 2).entry_price) * 1.2 * (1 - 1e-6):
                self.bad.append(("간격 아래 진입", sym, ts, stage))
        if real:
            self.orders.append((sym, ts, stage))
        if self.mid:                                    # 주문이 나가는 바로 그때 화면을 누른다
            self.api(self.mid, sym, ts, 1.0)

    def api(self, call, sym, ts, mult):
        from app.api.v1 import newpeak_live as A
        with self.e.S() as db:
            try:
                getattr(A, call)({"symbol": sym, "signal_ts": ts, "trigger_price": self.e.px * mult}, db, 1)
            except A.HTTPException:
                return
        (self.ended.add if call == "end_cycle" else self.ended.discard)((sym, ts))

    @initialize(sym=st.sampled_from(["AUSDT", "BUSDT"]))
    def first(self, sym):
        self.signal(sym)

    def quiet(self):
        self.e.start, self.e.add_err = "started", None
        assert self.e.run()["errors"] == []

    @rule(sym=st.sampled_from(["AUSDT", "BUSDT", "CUSDT"]))
    def signal(self, sym):
        self.e.now = (self.e.now // L.H4 + 1) * L.H4 + F.MIN
        ts = self.e.now // L.H4 * L.H4 - L.H4
        if not any(s == (sym, ts) for s in getattr(self, "seen", [])):
            self.seen = getattr(self, "seen", []) + [(sym, ts)]
            self.e.signal(sym, ts, self.e.px, self.e.px * 1.1)
            self.quiet()

    @rule(mins=st.sampled_from([1, 1, 6, 31, 300, 1500]), mid=st.sampled_from([None, None, "end_cycle", "set_price"]), crash=st.sampled_from([None, None, None, "before", "after"]),
          start=st.sampled_from(["started", "started", "stopped", "unconfirmed"]), add=st.sampled_from([None, None, "lost", ValueError("거절")]))
    def tick(self, mins, mid, crash, start, add):
        self.e.now += mins * F.MIN
        self.mid, self.crash, self.e.start, self.e.add_err = mid, crash, start, add
        try:
            assert self.e.run()["errors"] == []
        except Crash:
            self.e.lock.clear()                         # 죽은 워커의 잠금은 시간이 지나 풀린다
        self.mid = self.crash = None

    @rule(up=st.sampled_from([1.15, 1.3, 1.6]), signal_now=st.sampled_from([True, True, False]))
    def new_peak_and_turn(self, up, signal_now):
        t = self.e.now // L.H4 * L.H4 + L.H4
        F.peak_then_turn(self.e, t, self.e.px * up * 1.05, self.e.px * up)
        self.e.bars[1]["l"] = self.e.bars[1]["o"] = self.e.bars[0]["c"] = self.e.bars[0]["o"] = self.e.bars[0]["l"] = 1.0
        if signal_now:                                  # 신호까지만 만들고, 주문은 다음 tick 이 (끊김·죽음과 함께) 낸다
            self.quiet()

    @rule(m=st.sampled_from([0.6, 0.9, 1.05, 1.3]))
    def price(self, m):
        self.e.px = min(max(self.e.px * m, 1.0), 1e6)

    @rule(call=st.sampled_from(["set_price", "set_price", "end_cycle"]), mult=st.sampled_from([0.95, 1.0, 1.2]), pick=st.integers(0, 5), race=st.booleans())
    def screen(self, call, mult, pick, race):
        live = sorted({(r.symbol, int(r.signal_ts)) for r in self.e.rows() if not r.over})
        if live:
            self.race = race
            self.api(call, *live[pick % len(live)], mult)
            self.race = False

    @rule(up=st.sampled_from([1.2, 1.5]), wait=st.sampled_from([1, 7, 7]), again=st.booleans())
    def add_answer_lost(self, up, wait, again):
        """들고 있는 채 새 최고점 → 추가 주문의 답이 끊김 → 시간이 지남 → (사람이 다음 진입가를 정해 봄)."""
        self.new_peak_and_turn(up, True)
        self.tick(1, None, None, "started", "lost")
        self.tick(wait, None, None, "started", None)
        if again:
            self.screen("set_price", 1.0, 0, False)
        self.tick(1, None, None, "started", None)

    @rule(up=st.sampled_from([1.2, 1.5]), call=st.sampled_from(["set_price", "end_cycle"]), pick=st.integers(0, 5))
    def screen_races_the_next_stage(self, up, call, pick):
        """버린 신호가 있는 단계에 새 신호가 막 났을 때 화면을 누른다."""
        self.new_peak_and_turn(up, True)
        self.tick(1500, None, None, "started", None) if self.e.px < 1e5 else None
        self.new_peak_and_turn(up, False)
        self.screen(call, 1.0, pick, True)
        self.quiet()

    @rule(kind=st.sampled_from(["stop", "stop", "stop", "win", "human"]), pick=st.integers(0, 5))
    def close(self, kind, pick):
        with self.e.S() as db:
            sis = db.execute(F.select(F.SI).where(F.SI.status == "STAGE1_OPEN").order_by(F.SI.id)).scalars().all()
            if not sis:
                return
            si = sis[pick % len(sis)]
            si.status, si.realized_pnl, si.current_position_qty = "STOPPED", F.D("30" if kind == "win" else "-30"), F.D(0)
            si.stopped_at = F.datetime.fromtimestamp(self.e.now / 1000, F.timezone.utc)
            if kind == "stop":
                db.add(F.RiskEvent(strategy_instance_id=si.id, event_type="FORCE_STOP_LOSS_TRIGGERED", severity="CRITICAL", title="x", message="x"))
            db.commit()
        self.e.now += 10 * F.MIN

    @rule()
    def late_fill(self):
        if self.late and self.late[0] in self.e.book:
            i, u = self.late
            q = self.e.book[i]
            self.e.book[i] = [q[0] + u / F.D(str(self.e.px)), q[1], q[2]]
            self.late = None

    @rule(on=st.sampled_from([True, True, True, False]), loss=st.sampled_from([0.0, 0.0, -5000.0]))
    def switch(self, on, loss):
        self.on, self.e.loss = on, loss
        self.e.put(npl_mode="on" if on else "off")

    @invariant()
    def at_most_the_cap(self):
        assert not self.bad, self.bad
        rows = self.e.rows()
        assert len({(r.symbol, r.signal_ts) for r in rows if not r.over}) <= 2
        assert all(r.entry_price is not None for r in rows if r.status in ("OPEN", "CLOSED"))

    def teardown(self):
        self.mp.undo()


LadderMachine.TestCase.settings = settings(max_examples=int(os.environ.get("NPL_EXAMPLES", "60")), stateful_step_count=30, deadline=None, suppress_health_check=list(HealthCheck))
TestLadderMoneyRules = LadderMachine.TestCase


# ───── Fix 602 손절 없이 ─────
@settings(max_examples=200, deadline=None)
@given(st.floats(0.0001, 1e5), st.floats(0.01, 40), st.sampled_from([None, 3.0, 25.0, 60.0]), st.booleans(), st.sampled_from([5, 25, 90]))
def test_n5_no_stop_ladder_is_never_force_stopped_at_any_price(avg, times, roi, glob, groi):
    """N5 손절을 끈 사다리는 전역 손절이 켜져 있어도 어떤 가격에서도 강제손절 대상이 아니고, 다른 가족·켜진 포지션은 no_stop 이 아니다."""
    from decimal import Decimal as D
    from types import SimpleNamespace as NS
    from app.services import risk_service as RS
    on, thr = RS.resolve_force_sl(override_enabled=False, override_roi=roi, global_enabled=glob, global_roi=D(groi))
    assert not RS.force_sl_should_trigger(side="SHORT", avg_entry=D(str(avg)), mark_price=D(str(avg)) * D(str(times)), leverage=D(1), enabled=on, threshold=thr)
    assert N.no_stop(NS(entry_signal="npl", force_sl_enabled_override=False))
    assert not any(N.no_stop(NS(entry_signal=s, force_sl_enabled_override=o)) for s, o in (("npl", True), ("npl", None), ("pumpflip", False), (None, False)))
