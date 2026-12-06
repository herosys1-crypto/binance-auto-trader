"""Fix 514 속성 — SHORT 한 번 추가 방아쇠(find_add) + 워커 상태 전이."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from fractions import Fraction

from hypothesis import HealthCheck, given, settings, strategies as st

from app.workers.pump_flip_add_worker import find_add

H1 = 3_600_000
entries = st.floats(min_value=1e-6, max_value=1e5, allow_nan=False, allow_infinity=False)   # 밈코인 ~ 고가 코인
ratios = st.lists(st.floats(min_value=0.5, max_value=1.5, allow_nan=False), max_size=40)    # 종가 / 진입가


def _closes(entry, rs):
    return [((i + 1) * H1, entry * r) for i, r in enumerate(rs)]


def _qual(entry, sl, trig, c):
    """독립 기준: 유리수로 정확히 — 「종가 ≥ 진입 × (1+trig)」 이고 「종가 < 손절」."""
    return Fraction(c) >= Fraction(entry) * (1 + Fraction(trig)) and c < sl


def _near(entry, trig, c):
    lvl = entry * (1 + trig)
    return abs(c - lvl) <= 1e-9 * lvl     # 부동소수 경계 띠(구현은 1e-12 여유로 정확히 +trig 를 포함) — 이 띠 밖에서는 반드시 일치


@given(entries, ratios, st.floats(0.02, 0.24), st.floats(0.01, 0.3), st.integers(0, 45))
def test_first_qualifying_bar_matches_exact_reference(entry, rs, trig, slp, until_i):
    sl, until = entry * (1 + slp), until_i * H1
    cl = _closes(entry, rs)
    r = find_add(entry, sl, cl, 0, until, trig)
    window = [(t, c) for t, c in cl if 0 < t <= until]
    if any(_near(entry, trig, c) for _, c in window):
        return                                                    # 경계 띠는 아래 예시 시험(정확히 +10% → 추가)이 맡는다
    ok = [(t, c) for t, c in window if _qual(entry, sl, trig, c)]
    assert r == (ok[0] if ok else None)
    if r:
        assert r[1] < sl                                          # 추가는 손절 안쪽에서만


@given(entries, ratios, st.floats(0.02, 0.24), st.floats(0.0, 0.1))
def test_bigger_trigger_never_earlier(entry, rs, t1, d):
    t2 = min(0.24, t1 + d)
    cl = _closes(entry, rs)
    a = find_add(entry, entry * 1.25, cl, 0, 10**12, t1)
    b = find_add(entry, entry * 1.25, cl, 0, 10**12, t2)
    if b is not None:
        assert a is not None and a[0] <= b[0]


def test_exact_boundary_examples():
    for entry in (0.000724, 1.35, 100.0, 87_654.3):
        lvl = entry * 1.10
        assert find_add(entry, entry * 1.25, [(H1, lvl)], 0, 10 * H1, 0.10) == (H1, lvl)


# ---- 워커 상태 전이 (sqlite) ----
@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.lists(st.floats(0.85, 1.3, allow_nan=False), min_size=1, max_size=20),   # 1시간봉 종가 / 진입가
       st.integers(1, 25),                                                          # 1차 청산 시각(시간)
       st.sampled_from([Decimal("87.5"), Decimal("125")]),                          # 익절 / 손절
       st.lists(st.sampled_from(["run", "close", "run", "run"]), min_size=1, max_size=6))
def test_worker_state_machine(monkeypatch, rs, close_h, exit_px, ops):
    """불변식: 1차당 추가 ≤ 1 · 추가 진입 시각 > 1차 진입 · 추가 진입 ≤ 1차 청산 · 닫힌 추가의 청산 = 1차 청산 · 다시 돌려도 불변."""
    from sqlalchemy import BigInteger, create_engine
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import Session
    import app.integrations.binance.client as C
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    from app.workers import pump_flip_add_worker as A
    from app.workers import pump_flip_worker as W

    @compiles(BigInteger, "sqlite")
    def _bi(t, c, **kw):   # noqa: ANN001
        return "INTEGER"
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Row.__table__.create(eng)
    T0 = 1_796_400_000_000 // H1 * H1
    now = {"v": T0 + 30 * H1}
    kl = [[T0 + i * H1, "0", "0", "0", str(100.0 * r)] for i, r in enumerate(rs)]

    class BC:
        def __init__(self, **kw):
            pass

        def get_klines(self, symbol, interval, limit, start_time=None):
            return [k for k in kl if k[0] >= start_time][:limit]
    monkeypatch.setattr(A, "SessionLocal", lambda: Session(eng))
    monkeypatch.setattr(W, "_setting", lambda db, k, d: d)
    monkeypatch.setattr(W, "_now_ms", lambda: now["v"])
    monkeypatch.setattr(C, "get_ip_ban_remaining_sec", lambda: 0)
    monkeypatch.setattr(C, "BinanceClient", BC)
    monkeypatch.setattr("app.core.redis_client.get_redis_client", lambda: type("R", (), {"setex": lambda *a: None})())
    with Session(eng) as db:
        db.add(Row(mode="shadow", symbol="XUSDT", side="SHORT", signal_ts=T0 - 4 * H1, entry_ts=T0,
                   entry_price=Decimal("100"), sl_price=Decimal("125"), tp_price=Decimal("87.5"), status="OPEN",
                   opened_at=datetime.fromtimestamp(T0 / 1000, timezone.utc)))
        db.commit()
    closed_ms = T0 + close_h * H1
    for op in ops:
        if op == "close":
            with Session(eng) as db:
                b = db.query(Row).filter(Row.mode == "shadow").one()
                if b.status == "OPEN":
                    b.status, b.exit_price, b.exit_reason = "CLOSED", exit_px, "익절" if exit_px < 100 else "손절"
                    b.closed_at = datetime.fromtimestamp(closed_ms / 1000, timezone.utc)
                    db.commit()
        else:
            A.run_pump_flip_add_once()
        with Session(eng) as db:
            b = db.query(Row).filter(Row.mode == "shadow").one()
            adds = db.query(Row).filter(Row.mode == "add4h").all()
            assert len(adds) <= 1
            for a in adds:
                assert a.entry_ts > b.entry_ts and float(a.entry_price) >= 100 * 1.10 * (1 - 1e-12)
                if b.status == "CLOSED" and a.status == "CLOSED":
                    assert a.exit_price == b.exit_price and a.entry_ts <= closed_ms
    A.run_pump_flip_add_once()                                    # 마지막 한 번 더 = 멱등
    with Session(eng) as db:
        before = [(r.mode, r.status, r.entry_ts) for r in db.query(Row).order_by(Row.id).all()]
    A.run_pump_flip_add_once()
    with Session(eng) as db:
        assert before == [(r.mode, r.status, r.entry_ts) for r in db.query(Row).order_by(Row.id).all()]
