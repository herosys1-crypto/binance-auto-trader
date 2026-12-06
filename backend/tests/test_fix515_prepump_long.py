"""Fix 515 — 장기 하락 뒤 급등 초입 LONG 일봉 그림자 가족."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.services import prepump_long as P
from app.services.pump_flip import roi_pct

D1 = P.D1
T0 = 1_780_000_000_000 // D1 * D1


def mk(n=160, price=1.0, qv=100.0):
    return [{"t": T0 + i * D1, "o": price, "h": price, "l": price, "c": price, "qv": qv} for i in range(n)]


def setup_signal(dd=0.85, mult=6.0, dry=False):
    b = mk()
    b[100]["h"] = 1.0 / (1 - dd)                   # 120일 안 고점 → 전날 종가 1.0 의 낙폭 dd
    if dry:
        for x in b[:-21]:
            x["qv"] = 300.0                         # 90일 평균 > 20일 평균 / 0.7
    i = len(b) - 1
    b[i].update(o=1.0, c=1.2, h=1.25, l=0.99, qv=mult * 100.0)
    return b, i


def test_base_and_trigger_boundaries():
    p = P.Params()
    b, i = setup_signal(dd=0.80)
    assert P.base_at(b, i - 1, p)[0] == "dd80"
    b, i = setup_signal(dd=0.79)
    assert P.base_at(b, i - 1, p) is None                       # 마름 없음
    b, i = setup_signal(dd=0.75, dry=True)
    assert P.base_at(b, i - 1, p)[0] == "dd70dry"
    assert P.base_at(mk(), 119, p) is None                      # i < 120
    b, i = setup_signal(mult=5.0)
    assert P.trigger_at(b, i, p) == pytest.approx(5.0)          # 정확히 5배 → 방아쇠
    b, i = setup_signal(mult=4.99)
    assert P.trigger_at(b, i, p) is None
    b, i = setup_signal()
    b[i]["c"] = 0.99                                            # 음봉
    assert P.trigger_at(b, i, p) is None


def test_signal_levels():
    b, i = setup_signal()
    s = P.signal_at(b, i, P.Params())
    assert s["price"] == 1.2 and s["sl"] == pytest.approx(1.02) and s["tp"] == pytest.approx(1.8)
    assert s["entry_t"] == b[i]["t"] + D1 and s["base"] == "dd80"


def test_exit_rules():
    e, sl, tp = 1.0, 0.85, 1.5
    assert P.exit_on_bar(e, sl, tp, {"o": 1, "h": 1.6, "l": 0.8, "c": 1}) == (0.85, "손절")     # 같은 봉 → 손절
    assert P.exit_on_bar(e, sl, tp, {"o": 0.7, "h": 0.75, "l": 0.6, "c": 0.7}) == (0.7, "손절")  # 갭 → 시가
    assert P.exit_on_bar(e, sl, tp, {"o": 1, "h": 1.5, "l": 0.9, "c": 1}) == (1.5, "익절")
    flat = [{"t": T0 + k * D1, "o": 1, "h": 1.1, "l": 0.9, "c": 1.05} for k in range(40)]
    assert P.walk_exit(e, sl, tp, flat, 30) == (1.05, "기한", T0 + 29 * D1)
    assert P.walk_exit(e, sl, tp, flat[:29], 30) is None


def test_params_bounds():
    assert P.Params.from_dict({"vol_mult": 100, "sl": "x", "tp": float("nan"), "hold_days": 10}) == P.Params(hold_days=10)
    assert isinstance(P.Params.from_dict({"cooldown_days": 7.0}).cooldown_days, int)


def test_is_coin():
    assert P.is_coin({"underlyingType": "COIN", "underlyingSubType": ["Layer-2"]})
    assert not P.is_coin({"underlyingType": "EQUITY"})
    assert not P.is_coin({"underlyingType": "COIN", "underlyingSubType": ["TRADFI"]})
    assert not P.is_coin({})


def test_weekly_rsi_none_when_short():
    assert P.weekly_rsi(mk(30)) is None
    b = [{"t": T0 + i * D1, "o": 1, "h": 1, "l": 1, "c": 1 - i * 0.003, "qv": 1} for i in range(160)]
    assert P.weekly_rsi(b) < 40


# ---- 워커 (sqlite) ----
@pytest.fixture()
def env(monkeypatch):
    from sqlalchemy import BigInteger, create_engine
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import Session
    from app.models.pump_flip_trade import PumpFlipTrade
    import app.integrations.binance.client as C
    from app.workers import prepump_long_worker as PW
    from app.workers import pump_flip_worker as W

    @compiles(BigInteger, "sqlite")
    def _bi(t, c, **kw):   # noqa: ANN001
        return "INTEGER"
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    PumpFlipTrade.__table__.create(eng)
    state = {"mode": "shadow", "bars": {}, "now": 0}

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

        def get_exchange_info(self):
            return {"symbols": [
                {"symbol": "XUSDT", "quoteAsset": "USDT", "contractType": "PERPETUAL", "status": "TRADING", "underlyingType": "COIN"},
                {"symbol": "SNXXUSDT", "quoteAsset": "USDT", "contractType": "PERPETUAL", "status": "TRADING",
                 "underlyingType": "EQUITY", "underlyingSubType": ["TRADFI"]}]}

        def get_klines(self, symbol, interval, limit, start_time=None):
            assert interval == "1d" and symbol != "SNXXUSDT"
            return [[b["t"], b["o"], b["h"], b["l"], b["c"], 0, b["t"] + D1 - 1, b["qv"]] for b in state["bars"].get(symbol, [])][-limit:]
    monkeypatch.setattr(PW, "SessionLocal", lambda: Session(eng))
    monkeypatch.setattr(PW, "get_redis_client", lambda: red)
    monkeypatch.setattr(W, "_setting", lambda db, k, d: state["mode"] if k == "prepump_mode" else d)
    monkeypatch.setattr(W, "_now_ms", lambda: state["now"])
    monkeypatch.setattr(C, "get_ip_ban_remaining_sec", lambda: 0)
    monkeypatch.setattr(C, "BinanceClient", BC)
    return eng, state, PumpFlipTrade, PW, red


def _now_after(bars):
    return bars[-1]["t"] + D1 + 2 * 3_600_000          # 마지막 봉 마감 2시간 뒤 (조용한 시간 밖)


def test_worker_open_close_idempotent_cooldown(env):
    from sqlalchemy.orm import Session
    eng, state, Row, PW, red = env
    b, i = setup_signal()
    state["bars"]["XUSDT"] = b
    state["now"] = _now_after(b)
    s = PW.run_prepump_long_once()
    assert s["opened"] == 1 and s["universe"] == 1                 # SNXX(TradFi) 제외
    assert PW.run_prepump_long_once()["done"] == 0                 # 같은 날 다시 = 처리 안 함
    red.d.clear()
    PW.run_prepump_long_once()                                     # 상태가 지워져도 행은 하나(유니크·대기)
    with Session(eng) as db:
        rows = db.query(Row).all()
        assert len(rows) == 1 and rows[0].mode == "prepump" and rows[0].side == "LONG" and float(rows[0].entry_price) == 1.2
    nxt = dict(b[-1], t=b[-1]["t"] + D1, o=1.3, h=1.9, l=1.25, c=1.6, qv=100.0)
    b2 = b + [nxt]
    state["bars"]["XUSDT"] = b2
    state["now"] = _now_after(b2)
    s = PW.run_prepump_long_once()
    assert s["closed"] == 1
    with Session(eng) as db:
        r = db.query(Row).one()
        assert r.status == "CLOSED" and r.exit_reason == "익절" and float(r.exit_price) == pytest.approx(1.8)
        assert float(r.roi_pct) == pytest.approx(roi_pct("LONG", 1.2, 1.8, 2))
    # 대기 30일 안의 새 신호는 무시
    b3 = b2 + [dict(b2[-1], t=b2[-1]["t"] + D1, o=1.0, c=1.3, h=1.3, l=1.0, qv=5000.0)]
    for x in b3[-150:-2]:
        x["h"] = max(x["h"], 1.0)
    state["bars"]["XUSDT"] = b3
    state["now"] = _now_after(b3)
    PW.run_prepump_long_once()
    with Session(eng) as db:
        assert db.query(Row).count() == 1


def test_worker_off_and_quiet(env):
    eng, state, Row, PW, red = env
    b, i = setup_signal()
    state["bars"]["XUSDT"] = b
    state["mode"] = "off"
    state["now"] = _now_after(b)
    assert PW.run_prepump_long_once()["skipped"] == "off"
    state["mode"] = "shadow"
    state["now"] = b[-1]["t"] + D1 + 600_000                       # 마감 10분 뒤 = 조용한 시간
    assert PW.run_prepump_long_once()["skipped"] == "quiet"


def test_no_live_order_imports_and_scheduler_crlf():
    src = open("app/workers/prepump_long_worker.py", encoding="utf-8").read()
    for bad in ("pump_flip_live", "execution_service", "open_live", "strategy_service", "create_order"):
        assert bad not in src
    b = open("app/workers/scheduler_runner.py", "rb").read()
    assert b'id="prepump_long"' in b and b.count(b"\n") == b.count(b"\r\n")


def test_hold_counts_days_not_bars():
    """일봉 하나가 빠져도 기한은 날짜로 (/duel 감사)."""
    bars = [{"t": T0 + k * D1, "o": 1, "h": 1.1, "l": 0.9, "c": 1.0 + k / 1000} for k in range(40) if k != 5]
    px, why, t = P.walk_exit(1.0, 0.85, 1.5, bars, 30, entry_t=T0)
    assert why == "기한" and t == T0 + 29 * D1
