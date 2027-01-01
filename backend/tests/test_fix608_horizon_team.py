"""Fix 608 기간별 팀 가상 계좌 — 손으로 계산한 값 · DB 읽기 · 시간별 기록 · 화면 API · 주문 없음."""
import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.models.bundle_live import BundleDay
from app.models.pump_flip_trade import PumpFlipTrade
from app.services import horizon_team as T
from app.workers import horizon_team_worker as K

APP = Path(__file__).resolve().parents[1] / "app"
H, D, S = 3_600_000, T.D1, T.START
CFG = T.config({})


def tr(i, g, a, b, roi, side=1, sym="AUSDT"):
    return {"id": i, "group": g, "symbol": sym, "side": side, "entry_t": S + a * H, "entry": 1.0, "end": None if b is None else S + b * H, "roi": roi}


def rp(x, d, c, now, **k): return T.replay(x, d, c, S, now, **k)


def test_hand_computed_account():
    d0 = S // D
    a = rp([tr(1, "short", 1, 5, 36.0), tr(2, "mid", 6, 30, -15.0, -1), tr(3, "mid", 40, None, None)], {d0: 0.01, d0 + 1: -0.02}, CFG, S + 49 * H)
    c1 = 10_000 + 200 * .36                                                    # 단기: 10,000 의 2% = 200
    u2 = c1 * .02                                                              # 중기 금액은 그때 확정 잔액으로
    c2 = c1 + 10_000 * .01                                                     # 첫날 묶음은 그 날 0시 잔액에
    c3 = c2 - u2 * .15
    u3 = c3 * .02
    assert a["cash"] == pytest.approx(c3 - c2 * .02)
    assert a["parts"] == pytest.approx({"short": 72, "mid": -u2 * .15, "long": 100 - c2 * .02})
    assert [(h["id"], h["usdt"]) for h in a["open"]] == [(3, pytest.approx(u3))]
    assert a["curve"] == [(d0, 10_000), (d0 + 1, pytest.approx(c2)), (d0 + 2, pytest.approx(a["cash"]))]
    up, miss = T.unrealized(a["open"], {"AUSDT": 1.1})
    assert up == pytest.approx(u3 * (.1 - .002)) and miss == []


def test_close_frees_the_slot_for_an_entry_at_the_same_moment():
    c = {**CFG, "slots": 1}
    a = rp([tr(1, "mid", 1, 5, -15.0, -1), tr(2, "mid", 5, None, None), tr(3, "mid", 6, 7, 50.0), tr(4, "short", 6, None, None)], {}, c, S + 10 * H)
    assert [h["id"] for h in a["open"]] == [2, 4] and a["count"]["mid"]["full"] == 1 and a["parts"]["mid"] == pytest.approx(-30)


def test_loss_limit_stops_entries_and_bundle_but_lets_open_trades_finish():
    d0 = S // D
    x = [tr(1, "short", 30, 60, 10.0), tr(2, "short", 50, None, None)]
    a = rp(x, {d0: 0.0, d0 + 1: -0.25, d0 + 2: 0.5}, CFG, S + 100 * H)
    assert a["halted_at"] == S + 48 * H and a["parts"]["long"] == pytest.approx(-2500) and a["parts"]["short"] == pytest.approx(20)
    assert a["count"]["short"]["halted"] == 1 and a["open"] == []
    b = rp(x, {d0: 0.0, d0 + 1: 0.1, d0 + 2: 0.5}, CFG, S + 100 * H, halt_at=S + 40 * H)      # 평가 손실로 먼저 닿은 경우
    assert b["halted_at"] == S + 40 * H and b["parts"]["long"] == pytest.approx(1000) and b["count"]["short"]["halted"] == 1


def test_simultaneous_closes_are_summed_before_the_limit_is_checked():
    c = {**CFG, "pct": 20.0, "loss_pct": 10.0}
    for lose, win in ((1, 2), (2, 1)):                                          # 번호 순서와 상관없이
        a = rp([tr(lose, "mid", 1, 5, -60.0), tr(win, "mid", 1, 5, 60.0), tr(3, "mid", 5, None, None)], {}, c, S + 6 * H)
        assert a["halted_at"] is None and [h["id"] for h in a["open"]] == [3]
    a = rp([tr(1, "mid", 1, 5, -60.0), tr(2, "mid", 5, None, None)], {}, c, S + 6 * H)
    assert a["halted_at"] == S + 5 * H and a["open"] == []
    assert rp([], {}, c, S + 6 * H, halt_at=S + 5 * H)["halted_at"] == S + 5 * H and rp([], {}, c, S + 4 * H, halt_at=S + 5 * H)["halted_at"] is None


def test_unknown_results_are_counted_not_guessed():
    d0 = S // D
    a = rp([tr(1, "mid", 1, 2, None), tr(2, "mid", 1, 2, float("nan")), tr(3, "mid", -5, 2, 50.0)], {d0: None}, CFG, S + 25 * H)
    assert a["cash"] == 10_000 and a["count"]["mid"]["unknown"] == 2 and a["missing"] == [d0]
    up, miss = T.unrealized([{"symbol": "X", "entry": 1.0, "side": 1, "usdt": 5}, {"symbol": "Y", "entry": 1.0, "side": 1, "usdt": 5}], {"X": 0, "Y": Decimal("2")})
    assert miss == ["X"] and up == pytest.approx(5 * .998)


def test_broken_records_and_overflow_are_excluded_and_counted():
    bad = [{**tr(i, "mid", 1, 2, 50.0), "entry": e} for i, e in enumerate((0, -1.0, float("nan"), float("inf"), None))] + [tr(9, "mid", 5, 2, 50.0)]
    a = rp(bad, {}, CFG, S + 9 * H)
    assert a["cash"] == 10_000 and a["count"]["mid"]["bad"] == 6 and a["count"]["mid"]["closed"] == 0 and a["open"] == []
    b = rp([tr(1, "mid", 1, 2, 1e308), tr(2, "mid", 1, 2, -1e308), tr(3, "mid", 1, 3, 10.0)], {}, CFG, S + 9 * H)
    assert b["cash"] == pytest.approx(10_020) and b["count"]["mid"]["unknown"] == 2
    up, miss = T.unrealized([{"symbol": "X", "entry": 1e-200, "side": 1, "usdt": 5}], {"X": 1e200})
    assert up == 0 and miss == ["X"]


def test_config_falls_back_and_says_so():
    c = T.config({T.S_PCT: "abc", T.S_SLOTS: "2.5", T.S_LOSS: "", T.S_ON: "0"})
    assert (c["pct"], c["slots"], c["loss_pct"], c["on"]) == (2.0, 10, 20.0, False) and c["why"].count("기본값") == 3
    assert T.config({})["why"] == "" and T.snap_key(T.config({})) != T.snap_key(T.config({T.S_PCT: "4"}))


def test_drawdown_ignores_hours_without_prices():
    s = [{"t": 1, "eq": 110, "miss": False}, {"t": 2, "eq": 10, "miss": True}, {"t": 3, "eq": 99, "miss": False}]
    assert T.drawdown(s, 100) == pytest.approx(10)


class R:
    def __init__(self): self.h = {}
    def get(self, k): return self.h.get(k)
    def setex(self, k, ttl, v): self.h[k] = v
    def hset(self, k, f, v): self.h.setdefault(k, {})[f.encode()] = v.encode()
    def hgetall(self, k): return self.h.get(k, {})


@pytest.fixture
def db(monkeypatch):
    from app.models.system_setting import SystemSetting
    e = create_engine("sqlite://"); Base.metadata.create_all(e, tables=[PumpFlipTrade.__table__, BundleDay.__table__, SystemSetting.__table__])
    s = sessionmaker(bind=e, expire_on_commit=False)()
    monkeypatch.setattr(K, "SessionLocal", lambda: s); s.r = R()
    monkeypatch.setattr(K, "get_redis_client", lambda: s.r)
    s.calls = []
    monkeypatch.setattr(T, "fetch_prices", lambda: s.calls.append(1) or {k: .5 for k in ("AUSDT", "BUSDT", "ZUSDT")})
    return s


def row(i, mode, sym, a, b=None, roi=None, side="SHORT"):
    at = lambda h: datetime.fromtimestamp((S + h * H) / 1000, timezone.utc)     # noqa: E731
    return PumpFlipTrade(id=i, mode=mode, symbol=sym, side=side, signal_ts=S, entry_ts=S + a * H, entry_price=1, sl_price=1, tp_price=1, status="CLOSED" if b else "OPEN",
                         opened_at=at(a), closed_at=at(b) if b else None, roi_pct=roi)


def test_worker_reads_only_team_records(db):
    d0 = S // D
    db.add_all([row(1, "surge15", "AUSDT", 1, 4, 36, "LONG"), row(2, "tf_s1", "BUSDT", 2), row(3, "srg_up1", "CUSDT", 2, 4, 99), row(4, "shadow", "DUSDT", 2, 4, 99), row(5, "tf_s1", "EUSDT", -3, 4, 99),
                BundleDay(id=1, day=d0 - 1, status="SHADOW", weights={}, opens={}, info={}, paper_ret=Decimal("0.5")), BundleDay(id=2, day=d0, status="SHADOW", weights={}, opens={}, info={}, paper_ret=Decimal("0.01"))])
    db.commit()
    now = S + 26 * H + 11 * 60_000
    out = K.run_horizon_team_once(now)
    assert out["equity"] == pytest.approx(10_000 + 72 + 100 + 200 * (.5 - .002))
    key = T.snap_key(CFG)
    assert list(db.r.h[key]) == [str(S + 26 * H).encode()] and json.loads(db.r.h[key][str(S + 26 * H).encode()])["miss"] == 0
    K.run_horizon_team_once(now + 60_000)                                       # 같은 시간에 다시 돌아도 한 줄
    assert len(db.r.h[key]) == 1 and not db.new and not db.dirty


def test_snapshot_below_the_limit_halts_from_that_hour(db):
    key = T.snap_key(CFG)
    db.r.hset(key, str(S + H), json.dumps({"eq": 7000, "miss": 1}))             # 시세가 빠진 시각은 멈춤 근거가 아니다
    db.add(row(1, "tf_s1", "BUSDT", 5)); db.commit()
    assert T.board(db, db.r, S + 9 * H)["halted_at"] is None
    db.r.hset(key, str(S + 2 * H), json.dumps({"eq": 7999, "miss": 0}))
    b = T.board(db, db.r, S + 9 * H)
    assert b["halted_at"] == S + 2 * H and b["open"] == [] and b["drawdown_pct"] == pytest.approx(20.01)


def test_limit_seen_late_in_the_hour_does_not_erase_the_trade_that_caused_it(db, monkeypatch):
    now = S + H + 30 * 60_000
    db.add_all([row(1, "tf_s1", "AUSDT", 1 + 1 / 6), row(2, "tf_s1", "BUSDT", 1.75)]); db.commit()
    monkeypatch.setattr(T, "unrealized", lambda rows, marks: (-2100.0, []))    # 평가 손실로 한도에 닿은 시각 = 1시 30분
    assert K.run_horizon_team_once(now)["equity"] == 7900
    b = T.board(db, db.r, S + 9 * H)
    assert b["halted_at"] == now and [o["id"] for o in b["open"]] == [1] and b["count"]["mid"]["halted"] == 1


def test_future_snapshots_are_not_used(db):
    db.r.hset(T.snap_key(CFG), str(S + 10 * H), json.dumps({"at": S + 10 * H, "eq": 7000, "miss": 0}))
    b = T.board(db, db.r, S + 2 * H)
    assert b["halted_at"] is None and b["drawdown_pct"] == 0


def test_prices_are_shared_for_five_minutes_and_expire(db, monkeypatch):
    now = S + H
    assert T.prices(db.r, set(), now) == {} and db.calls == []                    # 든 거래가 없으면 묻지 않는다
    assert T.prices(db.r, {"AUSDT", "NOUSDT"}, now) == {"AUSDT": .5}
    T.prices(db.r, {"ZUSDT"}, now + 300_000)
    assert len(db.calls) == 1
    monkeypatch.setattr(T, "fetch_prices", lambda: (_ for _ in ()).throw(RuntimeError()))
    assert T.prices(db.r, {"AUSDT"}, now + 900_000) == {"AUSDT": .5} and T.prices(db.r, {"AUSDT"}, now + 900_001) == {}
    db.r.h[T.PRICE_KEY] = "깨짐"
    assert T.prices(db.r, {"AUSDT"}, now) == {}


def test_before_start_and_off_do_nothing(db):
    assert K.run_horizon_team_once(S - 1)["skipped"] == "시작 전" and db.r.h == {}
    from app.models.system_setting import SystemSetting
    db.add(SystemSetting(key=T.S_ON, value="0")); db.commit()
    assert K.run_horizon_team_once(S + H)["skipped"] == "off" and db.r.h == {}


def test_api_shape(db, monkeypatch):
    from app.api.v1 import horizon_team as A
    monkeypatch.setattr("app.core.redis_client.get_redis_client", lambda: db.r)
    monkeypatch.setattr(A.time, "time", lambda: (S + 30 * H) / 1000)
    db.add_all([row(1, "tf_s1", "BUSDT", 2), row(2, "surge15", "NOUSDT", 2, side="LONG")]); db.commit()
    x = A.board(db, 1)
    json.dumps(x)
    assert x["started"] and x["no_price"] == ["NOUSDT"] and [p["open"] for p in x["parts"]] == [1, 1, 0] and x["missing_days"] == ["2027-01-02"]
    assert {o["symbol"]: o["pnl"] for o in x["open"]} == {"BUSDT": pytest.approx(99.6), "NOUSDT": None}


def test_no_orders_and_wired():
    for f in ("services/horizon_team.py", "workers/horizon_team_worker.py", "api/v1/horizon_team.py"):
        s = (APP / f).read_text(encoding="utf-8")
        assert not any(w in s for w in ("execution_service", "ExecutionService", "StrategyInstance", ".commit(", ".add(", "place_order")), f
    assert 'id="horizon_team"' in (APP / "workers/scheduler_runner.py").read_text(encoding="utf-8")
    page = (APP / "static/auto-control.html").read_text(encoding="utf-8")
    assert '<div id="team"></div>' in page and "horizon-team.js" in page
