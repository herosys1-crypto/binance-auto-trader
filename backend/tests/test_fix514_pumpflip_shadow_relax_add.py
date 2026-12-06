"""Fix 514 — 급등 정점 4시간봉 조건 완화 그림자 가족 + SHORT 한 번 추가(2~3배) 그림자 기록."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.services import pump_flip as PF
from app.workers import pump_flip_add_worker as A
from app.workers import pump_flip_tf_worker as T
from app.workers import pump_flip_worker as W

H1 = 3_600_000
T0 = 1_796_400_000_000 // H1 * H1


# ---- ① 조건 완화 가족 ----
def test_relaxed_family_params_and_live_untouched():
    f = T.FAMS["4hx"]
    p = T.params_of(f, None)
    assert (p.rise48, p.rsi, p.width, p.long_max_dip) == (1.5, 75.0, 0.8, 0.30)
    assert f.tf_ms == W.H4 and f.interval == "4h" and f.db_mode == "shadow4x" and len(f.db_mode) <= 8
    assert f.universe == "armed4h"
    assert PF.Params() == PF.Params(rise48=2.0, rsi=80.0, width=1.0)          # 4H 실주문 기본 불변
    assert "4hx" not in {"1h", "1d"} and set(T.FAMS) == {"1h", "1d", "4hx"}


# ---- ② find_add ----
def closes(*pairs):
    return [(T0 + i * H1, c) for i, c in pairs]


def test_find_add_boundary_and_filters():
    e, sl = 100.0, 125.0
    assert A.find_add(e, sl, closes((1, 110.0)), T0, T0 + 10 * H1, 0.10) == (T0 + H1, 110.0)     # 정확히 +10%
    assert A.find_add(e, sl, closes((1, 109.99)), T0, T0 + 10 * H1, 0.10) is None
    assert A.find_add(e, sl, closes((0, 120.0)), T0, T0 + 10 * H1, 0.10) is None                # 진입 시각과 같은 봉
    assert A.find_add(e, sl, closes((5, 120.0)), T0, T0 + 4 * H1, 0.10) is None                 # until 뒤
    assert A.find_add(e, sl, closes((1, 125.0)), T0, T0 + 10 * H1, 0.10) is None                # 손절가 이상
    assert A.find_add(e, sl, closes((1, 111.0), (2, 115.0)), T0, T0 + 10 * H1, 0.10) == (T0 + H1, 111.0)   # 첫 봉만


def test_trigger_of_bounds():
    assert A.trigger_of(None) == 0.10 and A.trigger_of('{"trigger": 0.08}') == 0.08
    for bad in ('{"trigger": 0.5}', '{"trigger": 0.01}', '{"trigger": "x"}', "[1]", "{bad", '{"trigger": NaN}'):
        assert A.trigger_of(bad) == 0.10


# ---- ② 워커 (sqlite) ----
@pytest.fixture()
def env(monkeypatch):
    from sqlalchemy import BigInteger, create_engine
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import Session
    from app.models.pump_flip_trade import PumpFlipTrade
    import app.integrations.binance.client as C

    @compiles(BigInteger, "sqlite")
    def _bi(t, c, **kw):   # noqa: ANN001
        return "INTEGER"
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    PumpFlipTrade.__table__.create(eng)
    state = {"now": T0 + 20 * H1, "mode": "shadow", "klines": []}

    class _S(Session):
        pass
    monkeypatch.setattr(A, "SessionLocal", lambda: _S(eng))
    monkeypatch.setattr(W, "_setting", lambda db, k, d: state["mode"] if k == "pumpflip_add_mode" else d)
    monkeypatch.setattr(W, "_now_ms", lambda: state["now"])
    monkeypatch.setattr(C, "get_ip_ban_remaining_sec", lambda: 0)

    class BC:
        def __init__(self, **kw):
            pass

        def get_klines(self, symbol, interval, limit, start_time=None):
            assert interval == "1h"
            return [k for k in state["klines"] if k[0] >= start_time][:limit]
    monkeypatch.setattr(C, "BinanceClient", BC)
    monkeypatch.setattr("app.core.redis_client.get_redis_client", lambda: type("R", (), {"setex": lambda *a: None})())
    return eng, state, PumpFlipTrade


def _kl(i, c):
    return [T0 + i * H1, "0", "0", "0", str(c)]


def _base(db, Row, mode="shadow", side="SHORT"):
    db.add(Row(mode=mode, symbol="XUSDT", side=side, signal_ts=T0 - W.H4, entry_ts=T0, entry_price=Decimal("100"),
               sl_price=Decimal("125"), tp_price=Decimal("87.5"), status="OPEN",
               opened_at=datetime.fromtimestamp(T0 / 1000, timezone.utc)))
    db.commit()


def test_worker_open_then_close_and_idempotent(env):
    from sqlalchemy.orm import Session
    eng, state, Row = env
    with Session(eng) as db:
        _base(db, Row)
    state["klines"] = [_kl(0, 101), _kl(1, 104), _kl(2, 111), _kl(3, 112)]   # 봉 2(마감 T0+3H) 종가 111 = +11%
    s = A.run_pump_flip_add_once()
    assert s["added"] == 1 and s["closed"] == 0
    A.run_pump_flip_add_once()                                                # 두 번 돌려도 행 1개
    with Session(eng) as db:
        adds = db.query(Row).filter(Row.mode == "add4h").all()
        assert len(adds) == 1 and adds[0].entry_ts == T0 + 3 * H1 and float(adds[0].entry_price) == 111.0
        b = db.query(Row).filter(Row.mode == "shadow").one()
        b.status, b.exit_price, b.exit_reason = "CLOSED", Decimal("87.5"), "익절"
        b.closed_at = datetime.fromtimestamp((T0 + 30 * H1) / 1000, timezone.utc)
        db.commit()
    state["now"] = T0 + 31 * H1
    s = A.run_pump_flip_add_once()
    assert s["closed"] == 1
    with Session(eng) as db:
        a = db.query(Row).filter(Row.mode == "add4h").one()
        assert a.status == "CLOSED" and a.exit_reason == "익절"
        assert float(a.roi_pct) == pytest.approx(PF.roi_pct("SHORT", 111.0, 87.5, 2))


def test_worker_catches_up_when_base_already_closed(env):
    from sqlalchemy.orm import Session
    eng, state, Row = env
    with Session(eng) as db:
        _base(db, Row, mode="shadow4x")
        b = db.query(Row).one()
        b.status, b.exit_price, b.exit_reason = "CLOSED", Decimal("125"), "손절"
        b.closed_at = datetime.fromtimestamp((T0 + 5 * H1 + 600_000) / 1000, timezone.utc)
        db.commit()
    state["klines"] = [_kl(0, 101), _kl(1, 112), _kl(4, 124), _kl(6, 113)]  # 마감 T0+2H 112 → 추가 · T0+7H 는 1차 청산 뒤
    s = A.run_pump_flip_add_once()
    assert s["added"] == 1 and s["closed"] == 1
    with Session(eng) as db:
        a = db.query(Row).filter(Row.mode == "add4x").one()
        assert a.entry_ts == T0 + 2 * H1 and a.status == "CLOSED" and a.exit_reason == "손절"
        assert float(a.roi_pct) == pytest.approx(PF.roi_pct("SHORT", 112.0, 125.0, 2))


def test_worker_ignores_long_and_off(env):
    from sqlalchemy.orm import Session
    eng, state, Row = env
    with Session(eng) as db:
        _base(db, Row, side="LONG")
    state["klines"] = [_kl(1, 120)]
    assert A.run_pump_flip_add_once()["added"] == 0
    with Session(eng) as db:
        _base(db, Row, mode="shadow4x")
    state["mode"] = "off"
    assert A.run_pump_flip_add_once()["skipped"] == "off"
    with Session(eng) as db:
        assert db.query(Row).filter(Row.mode.in_(("add4h", "add4x"))).count() == 0


def test_no_live_order_imports():
    src = open("app/workers/pump_flip_add_worker.py", encoding="utf-8").read()
    for bad in ("pump_flip_live", "execution_service", "open_live", "strategy_service", "create_order"):
        assert bad not in src


def test_scheduler_job_registered_crlf():
    b = open("app/workers/scheduler_runner.py", "rb").read()
    assert b'id="pump_flip_add"' in b and b.count(b"\n") == b.count(b"\r\n")


def test_add_after_base_close_is_voided(env):
    from sqlalchemy.orm import Session
    eng, state, Row = env
    with Session(eng) as db:
        _base(db, Row)
    state["klines"] = [_kl(2, 111)]                         # 추가 = 마감 T0+3H
    assert A.run_pump_flip_add_once()["added"] == 1
    with Session(eng) as db:                                # 1차 청산이 늦게 기록됨: 실제 청산 T0+2H (추가보다 앞)
        b = db.query(Row).filter(Row.mode == "shadow").one()
        b.status, b.exit_price, b.exit_reason = "CLOSED", Decimal("125"), "손절"
        b.closed_at = datetime.fromtimestamp((T0 + 2 * H1) / 1000, timezone.utc)
        db.commit()
    s = A.run_pump_flip_add_once()
    assert s.get("voided") == 1
    with Session(eng) as db:
        assert db.query(Row).filter(Row.mode == "add4h").count() == 0


def test_open_add_outside_window_still_closed(env):
    from sqlalchemy.orm import Session
    eng, state, Row = env
    with Session(eng) as db:
        _base(db, Row)
    state["klines"] = [_kl(2, 111)]
    A.run_pump_flip_add_once()
    with Session(eng) as db:                                # 1차가 오래전에 닫혀 조회 창(닫힘 2일) 밖
        b = db.query(Row).filter(Row.mode == "shadow").one()
        b.status, b.exit_price, b.exit_reason = "CLOSED", Decimal("87.5"), "익절"
        b.closed_at = datetime.fromtimestamp((T0 + 10 * H1) / 1000, timezone.utc)
        db.commit()
    state["now"] = T0 + 5 * 24 * H1
    assert A.run_pump_flip_add_once()["closed"] == 1


def test_ban_mid_run_still_closes(env, monkeypatch):
    from sqlalchemy.orm import Session
    eng, state, Row = env
    with Session(eng) as db:
        _base(db, Row)
    state["klines"] = [_kl(2, 111)]
    A.run_pump_flip_add_once()
    with Session(eng) as db:
        b = db.query(Row).filter(Row.mode == "shadow").one()
        b.status, b.exit_price, b.exit_reason = "CLOSED", Decimal("87.5"), "익절"
        b.closed_at = datetime.fromtimestamp((T0 + 10 * H1) / 1000, timezone.utc)
        db.add(Row(mode="shadow", symbol="YUSDT", side="SHORT", signal_ts=T0, entry_ts=T0, entry_price=Decimal("100"),
                   sl_price=Decimal("125"), tp_price=Decimal("87.5"), status="OPEN",
                   opened_at=datetime.fromtimestamp(T0 / 1000, timezone.utc)))
        db.commit()
    state["now"] = T0 + 11 * H1

    def _raise(*a, **k):
        raise W.Banned()
    import app.integrations.binance.client as C
    calls = {"n": 0}

    def ban():
        calls["n"] += 1
        return 0 if calls["n"] == 1 else 5            # 회차 시작은 통과, 조회 직전 차단
    monkeypatch.setattr(C, "get_ip_ban_remaining_sec", ban)
    s = A.run_pump_flip_add_once()
    assert s["closed"] == 1 and s["skipped"] == "ip_ban_mid"
