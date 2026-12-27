"""Fix 599 — 새 최고점 사다리 실주문 워커. 거래소·엔진은 가짜, DB 는 sqlite."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace as NS

import pytest
from sqlalchemy import BigInteger, create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.models.newpeak_live_stage import NewpeakLiveStage as Row
from app.models.pump_flip_trade import PumpFlipTrade as Sh
from app.models.risk_event import RiskEvent
from app.models.strategy_instance import StrategyInstance as SI
from app.models.system_setting import SystemSetting
from app.services import newpeak_ladder as L
from app.services import newpeak_live as N
from app.workers import newpeak_live_worker as LW

T0 = 1_798_000_000_000 // L.H4 * L.H4
MIN = 60_000
ON = {"npl_mode": "on", "npl_loss_breaker_usdt": "5000", "npl_gap_2": "0", "npl_gap_3": "0", "npl_gap_4": "0", "npl_no_stop": "0"}     # 간격은 아래 Fix 600 시험이 따로 본다


@compiles(BigInteger, "sqlite")
def _bi(*a, **k):
    return "INTEGER"


@compiles(JSONB, "sqlite")
def _js(*a, **k):
    return "JSON"


def make_env(monkeypatch, tables=None):
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(eng, tables=tables)
    S = sessionmaker(bind=eng, autoflush=False, expire_on_commit=True, future=True)
    e = NS(S=S, now=T0 + 5 * MIN, px=100.0, bars=[], tg=[], started=[], added=[], create_err=None, start="started", add_err=None, pos=None, loss=0.0, lock={})

    class R:
        def set(s, k, v, nx=False, ex=None):
            if nx and k in e.lock:
                return False
            e.lock[k] = v
            return True
        def get(s, k): return e.lock.get(k)
        def delete(s, *k): [e.lock.pop(x, None) for x in k]
        def setex(s, k, t, v): e.lock[k] = v
        def eval(s, script, n, k, *a): return e.lock.pop(k, None) and 1

    class Svc:
        def __init__(s, db): s.db = db
        def create_strategy_instance(s, **k):
            if e.create_err:
                raise e.create_err
            si = SI(user_id=1, exchange_account_id=1, strategy_template_id=k["strategy_template_id"], symbol_id=1, symbol=k["symbol"], side="SHORT", start_price=k["start_price"],
                    leverage=1, total_capital=D("1"), status="WAITING", entry_origin=k["entry_origin"], current_stage=0)
            s.db.add(si); s.db.commit()
            return si

    def start(db, si, acc, *, code):
        e.started.append(si.id)
        if e.start != "started":
            si.status = "STOPPED" if e.start == "stopped" else "WAITING"
        else:
            usdt = float(db.get(__import__("app.models.strategy_template", fromlist=["x"]).StrategyTemplate, si.strategy_template_id).total_capital)
            si.status, si.avg_entry_price, si.current_position_qty = "STAGE1_OPEN", D(str(e.px)), D(str(-usdt / e.px))
            e.pos = [D(str(usdt / e.px)), D(str(e.px)), D("0")]
        db.commit()
        return e.start, "" if e.start == "started" else "거절됨"

    class Ex:
        client = NS(get_position_risk=lambda symbol: [{"symbol": symbol, "positionSide": "SHORT", "positionAmt": str(-e.pos[0]), "entryPrice": str(e.pos[1]), "liquidationPrice": str(e.pos[2])}])
        def add_position_now(s, iid, *, amount_usdt, order_type, mode, origin):
            assert (order_type, mode, origin) == ("MARKET", "preserve", "pump_extend")
            e.added.append(float(amount_usdt))
            if e.add_err != "lost" and e.add_err is not None:
                raise e.add_err
            if e.add_err == "lost":
                raise TimeoutError("x")
            q = amount_usdt / D(str(e.px))
            e.pos = [e.pos[0] + q, (e.pos[0] * e.pos[1] + amount_usdt) / (e.pos[0] + q), D("0")]
    import app.core.redis_client as rc
    import app.integrations.binance.client as bc
    import app.services.auto_entry_start as aes
    import app.services.family_loss_breaker as flb
    import app.services.notification_service as ns
    import app.services.pump_flip_live as pl
    import app.services.strategy_service as ss
    r = R()
    for m, k, v in ((LW, "SessionLocal", S), (rc, "get_redis_client", lambda: r), (LW.W, "_now_ms", lambda: e.now), (LW.W, "_last_price", lambda b, s: e.px), (bc, "get_ip_ban_remaining_sec", lambda: 0),
                    (aes, "start_or_stop", start), (aes, "_exec_for", lambda db, a: Ex()), (flb, "state", lambda db, k: {"tripped": False, "pnl": e.loss}), (pl, "_mainnet_account_id", lambda db: 1),
                    (pl, "confirmed_coin", lambda db, s: (True, "")), (ss, "StrategyService", Svc), (LW.Ctx, "bars4", lambda s, sym, start: [b for b in e.bars if start <= b["t"] and b["t"] + L.H4 <= e.now])):
        monkeypatch.setattr(m, k, v)
    monkeypatch.setattr(ns, "NotificationService", lambda db: NS(send_system_alert=lambda title, body: e.tg.append(body)))

    def put(**kv):
        with S() as db:
            for k, v in kv.items():
                x = db.get(SystemSetting, k) or SystemSetting(key=k)
                x.value, x.updated_at = v, datetime.fromtimestamp((T0 - L.H4) / 1000, timezone.utc)
                db.add(x)
            db.commit()

    def signal(sym="XUSDT", ts=T0 - L.H4, price=100.0, hi=110.0):
        with S() as db:
            db.add(Sh(mode="npk1", symbol=sym, side="SHORT", signal_ts=ts, entry_ts=ts + L.H4, entry_price=D(str(price)), sl_price=D("1"), tp_price=D("1"), hi7=D(str(hi)), status="OPEN",
                      opened_at=datetime.fromtimestamp((ts + L.H4) / 1000, timezone.utc)))
            db.commit()

    def close(pnl, stopped, minutes=10):
        with S() as db:
            si = db.execute(select(SI).where(SI.status == "STAGE1_OPEN")).scalar_one()
            si.status, si.realized_pnl, si.current_position_qty, si.stopped_at = "STOPPED", D(str(pnl)), D(0), datetime.fromtimestamp(e.now / 1000, timezone.utc)
            if stopped:
                db.add(RiskEvent(strategy_instance_id=si.id, event_type="FORCE_STOP_LOSS_TRIGGERED", severity="CRITICAL", title="x", message="x"))
            db.commit()
        e.now += minutes * MIN

    def rows():
        with S() as db:
            return db.execute(select(Row).order_by(Row.signal_ts, Row.symbol, Row.stage)).scalars().all()
    e.put, e.signal, e.close, e.rows, e.run = put, signal, close, rows, lambda: LW.run_newpeak_live_once()
    return e


@pytest.fixture
def env(monkeypatch):
    return make_env(monkeypatch)


def peak_then_turn(e, start, hi, close):
    """새 최고점 봉 + 꺾인 봉을 붙이고 그 마감 직후로 간다."""
    e.bars = [{"t": start - L.H4, "o": 100, "h": 101, "l": 99, "c": 100}, {"t": start, "o": 100, "h": hi, "l": 99, "c": hi - 1}, {"t": start + L.H4, "o": hi - 1, "h": hi - 1, "l": close - 1, "c": close}]
    e.now, e.px = start + 2 * L.H4 + 2 * MIN, close


def test_nothing_is_ordered_until_the_owner_turns_it_on(env):
    env.signal()
    for s in ({}, {"npl_mode": "on"}, {"npl_mode": "on", "npl_loss_breaker_usdt": "0"}, {**ON, "npl_usdt_3": "abc"}, {**ON, "npl_usdt_3": "1200", "npl_entry_up_1": "-3"}):
        env.put(**s)
        assert env.run()["ok"] is False and not env.started and not env.rows()


def test_whole_ladder(env):
    env.put(**ON); env.signal()
    env.run()
    a = env.rows()[0]
    assert (a.status, float(a.usdt), float(a.entry_price), env.started) == ("OPEN", 100, 100, [1])
    with env.S() as db:
        si = db.get(SI, 1)
        assert (si.force_sl_enabled_override, si.force_sl_roi_override, si.entry_signal, si.entry_origin) == (True, 25, "npl", "auto_npl") and float(si.tp1_pct_override) == 20
    env.run(); assert env.started == [1]                                            # 다시 돌아도 한 번
    env.close(-25.2, True); env.run()                                               # 1단계 손절 → 순환은 이어진다
    assert env.rows()[0].status == "CLOSED" and not env.rows()[0].over
    env.run(); assert len(env.rows()) == 1                                          # 새 최고점 전에는 다음 단계 없음
    peak_then_turn(env, T0 + 2 * L.H4, 140, 130); env.run(); env.run()
    b = env.rows()[1]
    assert (b.stage, b.status, float(b.usdt), float(b.entry_price), float(b.ref), env.started) == (2, "OPEN", 300, 130, 140, [1, 2])
    with env.S() as db:                                                             # 잃은 25.2 + 든 돈 10% → 20% 가 바닥
        assert float(db.get(SI, 2).tp1_pct_override) == 20
    peak_then_turn(env, T0 + 6 * L.H4, 155, 150); env.run(); env.run()              # 들고 있는 채로 3단계
    c = env.rows()[2]
    assert env.added == [1200.0] and (c.status, c.instance_id, float(c.entry_price)) == ("OPEN", 2, 150) and env.started == [1, 2]
    with env.S() as db:
        si = db.get(SI, 2); avg = 1500 / (300 / 130 + 1200 / 150)
        assert float(si.avg_entry_price) == pytest.approx(avg) and float(si.current_position_qty) == pytest.approx(-(300 / 130 + 8)) and si.force_sl_roi_override == 25
    env.run(); assert env.added == [1200.0]
    env.close(300.0, False); env.run()
    r = env.rows()
    assert all(x.over for x in r) and [x.exit_reason for x in r] == ["손절", "익절", "익절"] and float(r[1].pnl) == 60 and float(r[2].pnl) == 240
    s = N.summary(r)
    assert (s["cycles"], s["wins"], s["pnl"], s["stages"][2]["ended"]) == (1, 1, 274.8, 1)


GAP25 = {"npl_mode": "on", "npl_loss_breaker_usdt": "5000", "npl_gap_2": "25", "npl_gap_3": "25", "npl_gap_4": "25", "npl_no_stop": "0"}


@pytest.mark.parametrize("close,n", [(124.9, 1), (125.0, 2), (131.0, 2)])
def test_gap_next_stage_needs_25_percent_above_the_last_entry(env, close, n):
    """Fix 600: 새 최고점이고 꺾여도 앞 진입가 +25% 아래면 다음 단계는 없다."""
    env.put(**GAP25); env.signal(); env.run(); env.close(-25.2, True); env.run()
    peak_then_turn(env, T0 + 2 * L.H4, 140, close); env.run(); env.run()
    assert len(env.rows()) == n and env.started == [1, 2][:n]


def test_gap_entry_price_never_slips_below_the_gap(env):
    env.put(**GAP25); env.signal(); env.run(); env.close(-25.2, True); env.run()
    peak_then_turn(env, T0 + 2 * L.H4, 140, 125.5); env.px = 124.6; env.run(); env.run()
    b = env.rows()[1]
    assert (b.status, float(b.trigger_price)) == ("WAIT", 125) and env.started == [1]
    env.px = 125.0; env.run(); assert env.started == [1, 2]


def test_gap_is_measured_from_the_stage_just_before(env):
    """3단계 기준은 2단계 진입가(1단계가 아니라)."""
    env.put(**GAP25); env.signal(); env.run(); env.close(-25.2, True); env.run()
    peak_then_turn(env, T0 + 2 * L.H4, 140, 130); env.run(); env.run(); assert env.started == [1, 2]
    peak_then_turn(env, T0 + 6 * L.H4, 170, 160); env.run(); env.run(); assert len(env.rows()) == 2      # 130 × 1.25 = 162.5
    peak_then_turn(env, T0 + 10 * L.H4, 180, 163); env.run(); env.run(); assert env.added == [1200.0]


def test_gap_per_stage_setting_bad_value_and_manual_price(env):
    from app.api.v1 import newpeak_live as A
    env.put(**{**GAP25, "npl_gap_2": "abc"}); env.signal(); assert env.run()["ok"] is False and not env.started
    env.put(npl_gap_2="10"); env.run(); assert env.started == [1]
    peak_then_turn(env, T0 + L.H4, 120, 112); env.run(); env.run(); assert env.added == [300.0]
    with env.S() as db:                                                             # 사람이 직접 정한 진입가는 간격보다 우선
        assert A.set_price({"symbol": "XUSDT", "signal_ts": T0 - L.H4, "trigger_price": 115}, db, 1)["stage"] == 3
        assert A.board(db, 1)["summary"]["stages"][3]["study_pct"] == 4             # 10·25·25 평균 = 20% 시험과 비교
    env.px = 116; env.run(); assert env.added == [300.0, 1200.0]


def test_human_close_ends_the_cycle(env):
    env.put(**ON); env.signal(); env.run(); env.close(-3, False); env.run()
    assert env.rows()[0].over and env.rows()[0].exit_reason == "사람·기타"


def test_pnl_is_read_only_after_it_settles(env):
    env.put(**ON); env.signal(); env.run(); env.close(-25, True, minutes=1); env.run()
    assert env.rows()[0].status == "OPEN"


def test_entry_price_offset_and_expiry(env):
    env.put(**ON, npl_entry_up_1="7"); env.signal(); env.run()
    assert env.rows()[0].status == "WAIT" and float(env.rows()[0].trigger_price) == 107 and not env.started
    env.px = 119; env.run(); assert not env.started                                 # 10% 넘게 지나침 = 급등 중
    env.px = 108; env.run(); assert env.started == [1] and float(env.rows()[0].entry_price) == 108 and float(env.rows()[0].ref) == 110
    env.signal("YUSDT", T0, 100); env.close(50, False); env.now = T0 + L.H4 + MIN; env.px = 100; env.run()
    y = [r for r in env.rows() if r.symbol == "YUSDT"][0]
    assert y.status == "WAIT"
    env.now += 25 * L.H1; env.run()
    y = [r for r in env.rows() if r.symbol == "YUSDT"][0]
    assert y.status == "EXPIRED" and y.over and env.started == [1]


def test_refused_order_waits_30_minutes_and_tells_once(env):
    env.put(**ON); env.signal(); env.create_err = ValueError("가용 잔액 부족\n설명"); env.run()
    assert env.rows()[0].status == "WAIT" and env.rows()[0].note == "가용 잔액 부족" and sum("잔액 부족" in t for t in env.tg) == 1
    env.create_err = None; env.now += MIN; env.run(); assert not env.started
    env.now += 30 * MIN; env.run(); assert env.started == [1]


def test_start_failure_without_order_is_retried_not_counted_as_open(env):
    env.put(**ON); env.signal(); env.start = "stopped"; env.run()
    assert env.rows()[0].status == "WAIT" and env.rows()[0].instance_id is None
    env.start = "started"; env.now += 31 * MIN; env.run()
    assert env.rows()[0].status == "OPEN" and env.started == [1, 2]


def test_unconfirmed_start_is_kept_and_reported(env):
    env.put(**ON); env.signal(); env.start = "unconfirmed"; env.run(); env.run()
    assert env.rows()[0].status == "OPEN" and env.started == [1] and any("확인 필요" in t for t in env.tg)


def _sent(env, **kv):
    env.put(**ON); env.signal(); env.run()
    with env.S() as db:
        r = db.execute(select(Row)).scalar_one()
        for k, v in kv.items():
            setattr(r, k, v)
        db.commit()


def test_crash_between_saved_and_order(env):
    _sent(env, status="SENT", instance_id=None, entry_ts=None, sent_at=T0)          # 만들던 인스턴스를 못 찾음 = 주문 없음
    env.now = T0 + 10 * MIN; env.run()
    assert env.rows()[0].status == "WAIT" and env.started == [1]


def test_crash_after_instance_is_linked_never_orders_twice(env):
    _sent(env, status="SENT", entry_ts=None)
    env.run(); env.run()
    assert env.rows()[0].status == "OPEN" and env.started == [1] and any("도중 멈췄던" in t for t in env.tg)


def _to_add(env):
    env.put(**ON); env.signal(); env.run()
    peak_then_turn(env, T0 + L.H4, 120, 115)


def test_lost_add_answer_is_never_resent(env):
    _to_add(env); env.add_err = "lost"; env.run(); env.run()
    assert env.rows()[1].status == "SENT" and env.added == [300.0]
    env.now += 6 * MIN; env.run(); env.run()
    assert env.rows()[1].status == "UNKNOWN" and env.added == [300.0] and any("결과를 모릅니다" in t for t in env.tg)
    env.close(-20, True); env.run()
    assert env.rows()[1].status == "UNKNOWN" and env.rows()[0].over                 # 모르는 채 끝나면 다음 단계로 이어가지 않는다


def test_very_late_fill_is_still_picked_up(env):
    _to_add(env); env.add_err = "lost"; env.run(); env.run(); env.now += 6 * MIN; env.run()
    assert env.rows()[1].status == "UNKNOWN"
    env.pos = [env.pos[0] + D(300) / D(115), D("111"), D("0")]; env.now += MIN; env.run()
    assert env.rows()[1].status == "OPEN" and env.added == [300.0]


def test_partial_fill_with_error_is_not_retried(env):
    from app.workers import newpeak_live_worker as M
    _to_add(env); env.run()
    env.add_err = ValueError("x"); grow = env.pos[0]
    real = env.added.append
    class A(list):
        def append(s, v): super().append(v); env.pos[0] = grow * D("1.3")
    env.added = A(); env.run(); env.now += 31 * MIN; env.run(); env.run()
    assert env.added == [300.0] and env.rows()[1].status == "UNKNOWN"


def test_settling_waits_for_the_engine_lock(env, monkeypatch):
    import app.core.redis_lock as RL
    _to_add(env); env.add_err = "lost"; env.run(); env.run()
    env.pos = [env.pos[0] + D(300) / D(115), D("111"), D("0")]; env.lock["lock:strategy:1:tp_sl"] = "engine"
    monkeypatch.setattr(RL.time, "sleep", lambda s: None); monkeypatch.setattr(RL.time, "time", iter(range(0, 10**6, 5)).__next__)
    env.run(); assert env.rows()[1].status == "SENT"
    env.lock.clear(); env.run(); assert env.rows()[1].status == "OPEN"


def test_other_strategy_took_the_symbol_while_waiting(env):
    env.put(**ON, npl_entry_up_1="7"); env.signal(); env.run()
    with env.S() as db:
        db.add(SI(user_id=1, exchange_account_id=1, strategy_template_id=9, symbol_id=1, symbol="XUSDT", side="SHORT", start_price=1, leverage=2, total_capital=1, status="WAITING", current_stage=0)); db.commit()
    env.px = 108; env.run()
    assert not env.started and "같은 종목" in env.rows()[0].note


def _fast_lock(monkeypatch):
    import app.core.redis_lock as RL
    n = iter(range(0, 10**9))
    monkeypatch.setattr(RL, "time", NS(time=lambda: next(n), sleep=lambda s: None))


@pytest.mark.parametrize("call", ["end_cycle", "set_price"])
def test_screen_cannot_touch_a_cycle_while_the_order_goes_out(env, monkeypatch, call):
    """만료된 2단계 행을 워커가 다시 쓰는 순간 화면이 끼어들어도 같은 단계가 두 번 나가지 않는다."""
    from fastapi import HTTPException
    from app.api.v1 import newpeak_live as A
    _fast_lock(monkeypatch); _to_add(env); env.put(npl_entry_up_2="50"); env.run(); env.now += 25 * L.H1; env.run()
    assert env.rows()[1].status == "EXPIRED"
    env.put(npl_entry_up_2="0"); got = []
    class A2(list):
        def append(s, v):
            super().append(v)
            with env.S() as db:
                try:
                    getattr(A, call)({"symbol": "XUSDT", "signal_ts": T0 - L.H4, "trigger_price": 120}, db, 1); got.append(200)
                except HTTPException as x:
                    got.append(x.status_code)
    env.added = A2(); peak_then_turn(env, T0 + 12 * L.H4, 140, 130); env.run(); env.run(); env.run()
    assert got == [409] and env.added == [300.0] and env.rows()[1].status == "OPEN"


@pytest.mark.parametrize("st", ["STOPPING", "STOPPED"])
def test_close_on_binance_during_an_add_shouts_and_never_continues(env, st):
    _to_add(env); env.run()
    class A(list):
        def append(s, v):
            super().append(v)
            assert env.lock.get("lock:strategy:1:emergency_close") and env.lock.get("lock:strategy:1:tp_sl")    # 화면의 청산은 이 사이에 못 끼어든다
            env.pos[0] = D("0.000001")
            with env.S() as db:
                si = db.get(SI, 1); si.status, si.current_position_qty, si.realized_pnl, si.stopped_at = st, D(0), D("-15"), datetime.fromtimestamp(env.now / 1000, timezone.utc); db.commit()
    env.added = A(); env.run()
    assert env.rows()[1].status == "UNKNOWN" and sum("손절 없는 SHORT" in t for t in env.tg) == 1
    for _ in range(3):
        env.now += 5 * MIN; env.run()
    assert env.added == [300.0] and sum("손절 없는 SHORT" in t for t in env.tg) == 1
    assert "lock:strategy:1:emergency_close" not in env.lock


@pytest.fixture
def stop(env, monkeypatch):
    """진짜 종료 화면 코드 + 가짜 거래소."""
    import app.api.v1.strategies.lifecycle as LC
    import app.core.redis_client as rc
    import app.services.execution_service as X
    _fast_lock(monkeypatch); monkeypatch.setattr(X, "get_redis_client", rc.get_redis_client)
    class Cli:
        hook = None
        closed = []
        def cancel_all_orders(s, symbol=None):
            f, s.hook = s.hook, None
            f and f()
        def get_position_risk(s, symbol=None):
            return [{"symbol": symbol, "positionSide": "SHORT", "positionAmt": str(-env.pos[0]), "entryPrice": str(env.pos[1])}]
        def place_market_order(s, **k):
            q = D(str(k["quantity"])); env.pos[0] -= q; return {"orderId": 1, "status": "FILLED"}
    cli = Cli()
    def mk(db, **k):
        x = X.ExecutionService.__new__(X.ExecutionService); x.db, x.client, x.trade_client = db, cli, cli
        x.strategy_repo, x._new_client_order_id = NS(get_strategy=lambda i: db.get(SI, i)), lambda *a: "c"
        x.order_repo, x._verify_emergency_close_applied = NS(create=lambda o: None), lambda *a, **k: None
        return x
    monkeypatch.setattr(LC, "ExecutionService", mk); monkeypatch.setattr(LC, "decrypt_text", lambda s: "x")
    monkeypatch.setattr(LC, "ExchangeAccountRepository", lambda db: NS(get=lambda i: NS(api_key_enc="", api_secret_enc="", is_testnet=False)))
    monkeypatch.setattr(LC, "_fast_stop", lambda db, e, s, m: m)
    def go():
        with env.S() as db:
            r = LC.stop_strategy(1, NS(mode="emergency_stop"), db, 1)
            return r.status, r.message
    return NS(cli=cli, go=go)


def test_stop_button_racing_an_add_leaves_nothing_open(env, stop):
    """종료를 누른 도중 워커가 돌아도 추가 주문은 나가지 않고 전부 닫힌다."""
    _to_add(env); env.run(); stop.cli.hook = env.run
    assert stop.go()[0] == "STOPPING" and env.pos[0] == 0 and env.added == []
    env.run(); assert env.added == []


def test_stop_button_closes_what_the_exchange_holds(env, stop):
    _to_add(env); env.run(); env.run()
    with env.S() as db:
        db.get(SI, 1).current_position_qty = D("-1"); db.commit()                  # 기록이 옛 수량이어도
    assert env.pos[0] > 3 and stop.go()[0] == "STOPPING" and env.pos[0] == 0


def test_stop_button_during_an_add_says_it_is_not_closed(env, stop):
    _to_add(env); env.run(); got = []
    class A(list):
        def append(s, v):
            super().append(v); got.append(stop.go())
    env.added = A(); env.run()
    assert "닫히지 않았습니다" in got[0][1] and env.rows()[1].status == "OPEN"
    env.lock.pop("lock:strategy:1:npl_add", None); stop.go(); assert env.pos[0] == 0


@pytest.mark.parametrize("fails", [1, 2])
def test_stop_button_when_the_exchange_does_not_answer(env, stop, fails):
    """조회가 몇 번 실패해도 열린 포지션을 「이미 닫힘」으로 만들지 않는다."""
    from fastapi import HTTPException
    _to_add(env); real, n = stop.cli.get_position_risk, []
    def risk(symbol=None):
        n.append(1)
        if (len(n) == 2) if fails == 1 else True:
            raise TimeoutError
        return real(symbol)
    stop.cli.get_position_risk = risk
    assert stop.go()[0] == "STOPPING" and env.pos[0] == 0
    env.pos[0] = D("1")
    with env.S() as db:
        si = db.get(SI, 1); si.status, si.current_position_qty = "STAGE1_OPEN", D(0); db.commit()
    n.clear(); stop.cli.get_position_risk = lambda symbol=None: 1 / 0
    with pytest.raises(HTTPException) as x:
        stop.go()
    with env.S() as db:
        assert x.value.status_code == 502 and env.pos[0] == 1 and db.get(SI, 1).status == "STAGE1_OPEN"


def test_stop_button_works_when_redis_lock_is_stuck(env, stop):
    _to_add(env); env.lock["lock:strategy:1:npl_add"] = "dead"
    assert stop.go()[0] == "STOPPING" and env.pos[0] == 0


def test_screen_close_in_progress_blocks_the_add(env, monkeypatch):
    _fast_lock(monkeypatch); _to_add(env); env.run(); env.lock["lock:strategy:1:emergency_close"] = "human"; env.run()
    assert env.added == [] and env.rows()[1].status == "WAIT"


@pytest.mark.parametrize("change", ["off", "limit", "loss"])
def test_switch_and_limit_are_reread_right_before_the_order(env, monkeypatch, change):
    _to_add(env); env.run(); env.loss = -10.0
    def px(b, s):
        if change == "loss":
            env.loss = -5000.0
        else:
            env.put(**({"npl_mode": "off"} if change == "off" else {"npl_loss_breaker_usdt": "5"}))
        return 115.0
    monkeypatch.setattr(LW.W, "_last_price", px); env.run()
    assert env.added == [] and env.rows()[1].status == "WAIT"


def test_unlabelled_instance_after_a_crash_does_not_block_the_symbol(env, monkeypatch):
    import app.services.pump_flip_live as PL
    env.put(**ON); env.signal(); real = PL._tag
    class Crash(BaseException):
        pass
    def boom(*a, **k):
        raise Crash
    monkeypatch.setattr(PL, "_tag", boom)
    with pytest.raises(Crash):
        env.run()
    monkeypatch.setattr(PL, "_tag", real); env.lock.clear()
    env.now += 6 * MIN; env.run(); env.now += 31 * MIN; env.run()
    assert env.started == [2] and env.rows()[0].status == "OPEN"


def test_no_next_stage_by_hand_while_an_add_is_unknown(env):
    from fastapi import HTTPException
    from app.api.v1 import newpeak_live as A
    _to_add(env); env.add_err = "lost"; env.run(); env.run(); env.now += 6 * MIN; env.run()
    with env.S() as db, pytest.raises(HTTPException) as x:
        A.set_price({"symbol": "XUSDT", "signal_ts": T0 - L.H4, "trigger_price": 120}, db, 1)
    assert x.value.status_code == 409 and len(env.rows()) == 2


def test_crash_right_after_linking_keeps_an_entry_price(env, monkeypatch):
    import app.services.auto_entry_start as aes
    env.put(**ON); env.signal(); real = aes.start_or_stop
    class Crash(BaseException):
        pass
    def boom(*a, **k):
        real(*a, **k); raise Crash
    monkeypatch.setattr(aes, "start_or_stop", boom)
    with pytest.raises(Crash):
        env.run()
    monkeypatch.setattr(aes, "start_or_stop", real); env.lock.clear(); env.close(-25, True)
    for _ in range(3):
        assert env.run()["errors"] == []
    assert env.started == [1] and env.rows()[0].status == "CLOSED" and float(env.rows()[0].entry_price) == 100


def test_orphan_waiting_stage_closes_quietly(env):
    env.put(**ON)
    with env.S() as db:
        db.add(Row(symbol="XUSDT", signal_ts=T0, stage=2, usdt=300, status="EXPIRED", ref=1, sig_bar=0, signal_price=1, trigger_price=1, expires_at=0)); db.commit()
    assert env.run()["errors"] == [] and env.rows()[0].over


def test_high_before_the_entry_is_not_a_new_peak(env, monkeypatch):
    env.put(**ON, npl_entry_up_1="8"); env.signal(); env.run(); env.now = T0 + 3 * L.H1; env.px = 108; env.run()
    assert env.rows()[0].status == "OPEN"
    env.bars = [{"t": T0 - L.H4, "o": 110, "h": 113, "l": 108, "c": 112}, {"t": T0, "o": 112, "h": 120, "l": 107, "c": 108.5}]
    env.now, env.px = T0 + L.H4 + MIN, 108.5
    for after, n in ((None, 1), (109.0, 1), (120.0, 2)):                            # 못 받음 · 진입 뒤엔 109 까지만 · 진입 뒤에 120
        monkeypatch.setattr(LW.Ctx, "high_after", lambda s, sym, t: after); env.run()
        assert len(env.rows()) == n


def test_high_after_reads_only_minutes_after_the_entry(monkeypatch):
    t, seen = T0 + 90_500, {}
    def kl(**k):
        seen.update(k)
        return [[T0 + 60_000 * i, "1", str(500 - i), "1", "1"] for i in range(240)]
    cx = LW.Ctx(None, None, T0 + L.H4, {}); cx._bc = NS(get_klines=kl); LW._HIGH.clear()
    assert cx.high_after("X", t) == 498 and seen["start_time"] == T0 + 2 * MIN and seen["end_time"] == T0 + L.H4 - 1
    assert cx.high_after("Y", T0 + L.H4 - 1) == 0.0
    cx._bc = NS(get_klines=lambda **k: []); assert cx.high_after("Z", t) is None


def test_end_before_entry_closes_the_cycle(env):
    from app.api.v1 import newpeak_live as A
    env.put(**ON, npl_entry_up_1="7"); env.signal(); env.run()
    with env.S() as db:
        assert A.end_cycle({"symbol": "XUSDT", "signal_ts": T0 - L.H4}, db, 1) == {"held": False}
    env.px = 108; env.run(); assert not env.started and env.rows()[0].over


def test_late_fill_after_lost_answer_is_picked_up(env):
    _to_add(env); env.add_err = "lost"; env.run(); env.run()
    env.pos = [env.pos[0] + D(300) / D(115), D("111"), D("180")]; env.now += MIN; env.run()
    with env.S() as db:
        assert env.rows()[1].status == "OPEN" and db.get(SI, 1).avg_entry_price == 111 and db.get(SI, 1).liquidation_price == 180


def test_rejected_add_goes_back_to_waiting(env):
    _to_add(env); env.add_err = ValueError("증거금 부족"); env.run(); env.run(); env.run()
    assert env.rows()[1].status == "WAIT" and env.added == [300.0] and env.rows()[1].instance_id is None


def test_changed_position_is_not_extended(env):
    _to_add(env); env.pos[0] *= 2; env.run(); env.run()
    assert env.added == [] and "거래소 수량" in env.rows()[1].note


def test_loss_limit_and_switch_off_stop_new_money(env):
    _to_add(env); env.loss = -5000.0; env.run(); env.run()
    assert env.added == [] and "누적 손실" in env.rows()[1].note
    env.loss = 0.0; env.put(npl_mode="off"); env.now += MIN; env.run()
    assert env.added == []
    env.close(-20, True); env.run()                                                 # 꺼도 결과는 적는다
    assert env.rows()[0].status == "CLOSED"


def test_cancel_between_read_and_order(env, monkeypatch):
    _to_add(env)
    def px(b, s):
        with env.S() as db:
            r = db.execute(select(Row).where(Row.stage == 2)).scalar_one_or_none()
            if r:
                r.trigger_price = D("300"); db.commit()
        return 115.0
    env.run(); monkeypatch.setattr(LW.W, "_last_price", px); env.run()
    assert env.added == [] and env.rows()[1].status == "WAIT"


def test_one_symbol_at_a_time_and_only_fresh_signals(env):
    env.put(**ON); env.signal("BUSDT"); env.signal("AUSDT"); env.signal("OLDUSDT", T0 - 3 * L.H4); env.run(); env.run()
    assert [r.symbol for r in env.rows()] == ["AUSDT"]


def test_symbol_already_held_is_skipped(env):
    env.put(**ON); env.signal()
    with env.S() as db:
        db.add(SI(user_id=1, exchange_account_id=1, strategy_template_id=9, symbol_id=1, symbol="XUSDT", side="SHORT", start_price=1, leverage=2, total_capital=1, status="STAGE1_OPEN", current_stage=1)); db.commit()
    env.run(); assert not env.rows()


def test_shared_gates_know_the_family(env):
    from app.services import auto_family_registry as AF, copy_orders as CO, family_loss_breaker as FLB, pump_flip_live as PL
    from app.services.auto_trading_halt import family_exempt
    from app.services.tp_sl_orchestrator import FULL_TP_STYPES
    with env.S() as db:
        assert family_exempt(db, "auto_npl", "npl") is False
        env.put(**ON)
        assert family_exempt(db, "auto_npl", "npl") and not family_exempt(db, "auto_npl", "pumpflip")
        assert CO.eligible_parent(db, NS(entry_origin="auto_npl", copy_parent_id=None), "auto") is False
        db.add(SI(user_id=1, exchange_account_id=1, strategy_template_id=9, symbol_id=1, symbol="ZUSDT", side="SHORT", start_price=1, leverage=1, total_capital=1, status="STAGE1_OPEN", current_stage=1,
                  entry_signal="npl")); db.commit()
        assert [s.symbol for s in PL._active(db)] == ["ZUSDT"]                      # 1번도 이 종목을 피한다
    assert N.STYPE in FULL_TP_STYPES and FLB.CUMULATIVE["npl"] == "auto_npl" and AF.family_for(strategy_type=N.STYPE, template_name="NPL_X", entry_origin="auto_npl").key == "npl"


def test_api_price_and_end(env):
    from fastapi import HTTPException
    from app.api.v1 import newpeak_live as A
    env.put(**ON); env.signal(); env.run(); key = {"symbol": "XUSDT", "signal_ts": T0 - L.H4}
    with env.S() as db:
        for bad in (None, "x", 0, 10, 900, float("nan")):
            with pytest.raises(HTTPException):
                A.set_price({**key, "trigger_price": bad}, db, 1)
        assert A.set_price({**key, "trigger_price": "130"}, db, 1) == {"stage": 2, "trigger_price": 130.0}
        assert A.board(db, 1)["active"][0]["rows"][1]["edited"] is True
    env.px = 131; env.run(); assert env.added == [300.0]                            # 신호 없이 사람이 정한 값에서
    with env.S() as db:
        assert A.end_cycle(key, db, 1) == {"held": True}
    peak_then_turn(env, T0 + L.H4, 160, 150); env.run(); env.run(); assert env.added == [300.0]
    env.close(-80, True); env.run(); assert env.rows()[0].over and env.rows()[0].status == "CLOSED"


def test_panel_lists_every_setting():
    from app.services import auto_control as AC
    p = next(x for x in AC.panels() if x.fam == "npl")
    keys = {c.key for c in p.ctls} | {p.gate.key}
    assert set(N.SETTINGS) <= keys | {"npl_loss_breaker_usdt"} and p.gate.default == "shadow"
