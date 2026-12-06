"""Fix 516 — 급등 정점 진입 뒤 관리(그림자): 유리 추가 · 심각도 점수 · 가상 점수 청산 · 현황판."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.services import pump_flip as PF
from app.services import pump_flip_manage as G

H1 = G.H1
T0 = 1_796_400_000_000 // G.D1 * G.D1


def flat(n, c=100.0, qv=10.0, t0=T0 - 240 * H1):
    return [{"t": t0 + i * H1, "o": c, "h": c, "l": c, "c": c, "qv": qv} for i in range(n)]


def test_find_fav_add_boundaries():
    cl = [(T0 + H1, 95.0)]
    assert G.find_fav_add("SHORT", 100, 87.5, cl, T0, T0 + 9 * H1, 0.05) == (T0 + H1, 95.0)       # 정확히 5%
    assert G.find_fav_add("SHORT", 100, 87.5, [(T0 + H1, 95.01)], T0, T0 + 9 * H1, 0.05) is None
    assert G.find_fav_add("SHORT", 100, 87.5, [(T0 + H1, 87.5)], T0, T0 + 9 * H1, 0.05) is None    # 익절가 이하 = 이미 익절
    assert G.find_fav_add("LONG", 100, 130, [(T0 + H1, 105.0)], T0, T0 + 9 * H1, 0.05) == (T0 + H1, 105.0)
    assert G.find_fav_add("LONG", 100, 130, [(T0, 110.0)], T0, T0 + 9 * H1, 0.05) is None          # 진입 시각 봉 제외


def test_score_short_peak_break_and_bb():
    rows = flat(300)
    e_idx = 240
    for k in range(e_idx + 1, e_idx + 9):                                     # 진입 뒤 8시간 계속 상승
        x = rows[k]
        x["c"] = x["h"] = 100 + (k - e_idx) * 3
        x["o"] = x["l"] = x["c"] - 3
    ser = G.score_series(rows, rows[e_idx]["t"], "SHORT", peak=105.0, brk=90.0)
    at = {x["t"]: x for x in ser}
    x = at[rows[e_idx + 8]["t"] + H1]
    assert x["parts"][0]            # 4H 종가 > 정점
    assert x["parts"][5]            # 1H 볼밴 상단 위
    assert x["parts"][2]            # MACD 히스토 + · 증가
    assert 0 <= x["s"] <= 6
    long_ser = G.score_series(rows, rows[e_idx]["t"], "LONG", peak=105.0, brk=90.0)
    assert all(not y["parts"][0] for y in long_ser)                           # LONG 은 돌파선 아래 마감만


def test_first_cut_needs_adverse():
    ser = [{"t": T0 + H1, "c": 95.0, "s": 4, "parts": []}, {"t": T0 + 2 * H1, "c": 101.0, "s": 3, "parts": []}]
    assert G.first_cut(ser, "SHORT", 100.0, T0 + 9 * H1, 3)["t"] == T0 + 2 * H1     # 유리(95)일 땐 안 끊음
    assert G.first_cut(ser, "SHORT", 100.0, T0 + H1, 3) is None                    # until 뒤 제외


def test_params_bounds():
    assert G.MgrParams.from_dict({"fav_add": 0.5, "cut_score": 4, "warn_score": "x"}) == G.MgrParams(cut_score=4)


# ---- 워커 (sqlite) ----
@pytest.fixture()
def env(monkeypatch):
    from sqlalchemy import BigInteger, create_engine
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import Session
    from app.models.pump_flip_trade import PumpFlipTrade
    import app.integrations.binance.client as C
    from app.workers import pump_flip_add_worker as A
    from app.workers import pump_flip_worker as W

    @compiles(BigInteger, "sqlite")
    def _bi(t, c, **kw):   # noqa: ANN001
        return "INTEGER"
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    PumpFlipTrade.__table__.create(eng)
    state = {"now": T0 + 20 * H1, "rows": []}

    class R:
        def __init__(self):
            self.d = {}

        def get(self, k):
            return self.d.get(k)

        def setex(self, k, ttl, v):
            self.d[k] = v
    red = R()

    class BC:
        def __init__(self, **kw):
            pass

        def get_klines(self, symbol, interval, limit, start_time=None):
            return [[r["t"], r["o"], r["h"], r["l"], r["c"], 0, r["t"] + H1 - 1, r["qv"]]
                    for r in state["rows"] if r["t"] >= start_time][:limit]
    monkeypatch.setattr(A, "SessionLocal", lambda: Session(eng))
    monkeypatch.setattr(W, "_setting", lambda db, k, d: d)
    monkeypatch.setattr(W, "_now_ms", lambda: state["now"])
    monkeypatch.setattr(C, "get_ip_ban_remaining_sec", lambda: 0)
    monkeypatch.setattr(C, "BinanceClient", BC)
    monkeypatch.setattr("app.core.redis_client.get_redis_client", lambda: red)
    return eng, state, PumpFlipTrade, A, red


def _base(db, Row, side="SHORT", tp="87.5", sl="125"):
    db.add(Row(mode="shadow", symbol="XUSDT", side=side, signal_ts=T0 - 8 * H1, entry_ts=T0, entry_price=Decimal("100"),
               sl_price=Decimal(sl), tp_price=Decimal(tp), hi7=Decimal("104"), status="OPEN",
               opened_at=datetime.fromtimestamp(T0 / 1000, timezone.utc)))
    db.commit()


def test_worker_pyramid_open_close_and_board(env):
    import json
    from sqlalchemy.orm import Session
    eng, state, Row, A, red = env
    with Session(eng) as db:
        _base(db, Row)
    rows = flat(260)
    for k, c in ((240, 99.0), (241, 96.0), (242, 94.5), (243, 93.0)):     # 진입(T0) 뒤 마감 T0+3H 종가 94.5 = 유리 5.5%
        rows[k].update(o=c, h=c, l=c, c=c)
    state["rows"] = rows[:244]
    s = A.run_pump_flip_add_once()
    assert s["pyr"] == 1 and s["added"] == 0 and s["cut"] == 0
    A.run_pump_flip_add_once()                                             # 멱등
    with Session(eng) as db:
        p = db.query(Row).filter(Row.mode == "pyr4h").one()
        assert p.entry_ts == T0 + 3 * H1 and float(p.entry_price) == 94.5 and p.side == "SHORT"
    board = json.loads(red.d["pumpmgr:board"])["rows"]
    assert board and board[0]["sym"] == "XUSDT" and board[0]["pyr"] is True and board[0]["zones"]["fav_add"] == pytest.approx(95.0)
    with Session(eng) as db:
        b = db.query(Row).filter(Row.mode == "shadow").one()
        b.status, b.exit_price, b.exit_reason = "CLOSED", Decimal("87.5"), "익절"
        b.closed_at = datetime.fromtimestamp((T0 + 10 * H1) / 1000, timezone.utc)
        db.commit()
    state["now"] = T0 + 11 * H1
    s = A.run_pump_flip_add_once()
    assert s["closed"] == 1
    with Session(eng) as db:
        p = db.query(Row).filter(Row.mode == "pyr4h").one()
        assert p.status == "CLOSED" and float(p.roi_pct) == pytest.approx(PF.roi_pct("SHORT", 94.5, 87.5, 2))


def test_worker_cut_record_and_alert_once(env, monkeypatch):
    from sqlalchemy.orm import Session
    eng, state, Row, A, red = env
    with Session(eng) as db:
        _base(db, Row)
    monkeypatch.setattr(A.G, "score_series", lambda rows, e, side, pk, br: [
        {"t": T0 + H1, "c": 101.0, "s": 2, "parts": [True, True] + [False] * 4},
        {"t": T0 + 2 * H1, "c": 103.0, "s": 3, "parts": [True] * 3 + [False] * 3}])
    state["rows"] = flat(250)
    s = A.run_pump_flip_add_once()
    assert s["cut"] == 1
    with Session(eng) as db:
        c = db.query(Row).filter(Row.mode == "cut4h").one()
        assert c.status == "CLOSED" and c.exit_reason == "점수청산" and float(c.exit_price) == 103.0
        assert float(c.roi_pct) == pytest.approx(PF.roi_pct("SHORT", 100.0, 103.0, 2))
    assert red.d["pumpmgr:alert:shadow:XUSDT:%d" % (T0 - 8 * H1)] == "3"
    assert A._alert_up(red, type("B", (), {"mode": "shadow", "symbol": "XUSDT", "signal_ts": T0 - 8 * H1})(), 3) is False
    A.run_pump_flip_add_once()
    with Session(eng) as db:
        assert db.query(Row).filter(Row.mode == "cut4h").count() == 1


def test_long_never_adverse_added(env):
    from sqlalchemy.orm import Session
    eng, state, Row, A, red = env
    with Session(eng) as db:
        _base(db, Row, side="LONG", tp="130", sl="85")
    rows = flat(250)
    rows[241].update(o=88, h=88, l=88, c=88)                               # 불리 12%
    state["rows"] = rows
    A.run_pump_flip_add_once()
    with Session(eng) as db:
        assert db.query(Row).filter(Row.mode.in_(("add4h", "add4x"))).count() == 0


def test_modes_fit_varchar8():
    from app.workers import pump_flip_add_worker as A
    for m in list(A.BASE_TO_PYR.values()) + list(A.BASE_TO_CUT.values()):
        assert len(m) <= 8
    assert len("점수청산") <= 10


def test_cut_after_late_base_close_is_voided(env, monkeypatch):
    """1차 청산이 늦게 기록돼 점수 청산이 1차 청산 뒤에 찍혀 있으면 지운다 (/duel 감사)."""
    from sqlalchemy.orm import Session
    eng, state, Row, A, red = env
    with Session(eng) as db:
        _base(db, Row)
    monkeypatch.setattr(A.G, "score_series", lambda rows, e, side, pk, br: [
        {"t": T0 + 5 * H1, "c": 103.0, "s": 3, "parts": [True] * 3 + [False] * 3}])
    state["rows"] = flat(250)
    assert A.run_pump_flip_add_once()["cut"] == 1
    with Session(eng) as db:
        b = db.query(Row).filter(Row.mode == "shadow").one()
        b.status, b.exit_price, b.exit_reason = "CLOSED", Decimal("87.5"), "익절"
        b.closed_at = datetime.fromtimestamp((T0 + 2 * H1) / 1000, timezone.utc)
        db.commit()
    s = A.run_pump_flip_add_once()
    assert s.get("voided") == 1
    with Session(eng) as db:
        assert db.query(Row).filter(Row.mode == "cut4h").count() == 0
