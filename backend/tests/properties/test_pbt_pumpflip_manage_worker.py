"""Fix 516 속성 — 관리 워커 상태 전이 (Gemini 심판: 워커 DB 상태에도 속성 시험).

불변식 (임의 가격 경로 · 임의 실행 시각 · 임의 1차 청산 시각):
  · 1차당 불리 추가·유리 추가·점수 청산 행은 각각 최대 1개
  · 같은 시각에 다시 돌려도 DB 가 바뀌지 않는다(멱등)
  · 1차가 닫히면 추가 행은 열려 있지 않고, 1차 청산 뒤에 진입한 추가 행·청산된 점수 청산 행은 없다
  · 닫힌 추가 행의 ROI = roi_pct(1차 청산가) — 저장 자릿수 한 눈금(0.0001) 이내
"""
from __future__ import annotations

from contextlib import ExitStack
from datetime import datetime, timezone
from decimal import Decimal
from unittest import mock

import pytest
from hypothesis import example, given, settings, strategies as st

from app.services import pump_flip as PF
from app.services import pump_flip_manage as G

H1 = G.H1
T0 = 1_796_400_000_000 // G.D1 * G.D1


def _env(state):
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

    class R:
        def __init__(self):
            self.d = {}

        def get(self, k):
            return self.d.get(k)

        def setex(self, k, ttl, v):
            self.d[k] = v

    class BC:
        def __init__(self, **kw):
            pass

        def get_klines(self, symbol, interval, limit, start_time=None):
            return [[r["t"], r["o"], r["h"], r["l"], r["c"], 0, r["t"] + H1 - 1, r["qv"]]
                    for r in state["rows"] if r["t"] >= start_time and r["t"] + H1 <= state["now"]][:limit]
    red = R()
    stack = ExitStack()
    stack.enter_context(mock.patch.object(A, "SessionLocal", lambda: Session(eng)))
    stack.enter_context(mock.patch.object(W, "_setting", lambda db, k, d: d))
    stack.enter_context(mock.patch.object(W, "_now_ms", lambda: state["now"]))
    stack.enter_context(mock.patch.object(C, "get_ip_ban_remaining_sec", lambda: 0))
    stack.enter_context(mock.patch.object(C, "BinanceClient", BC))
    stack.enter_context(mock.patch("app.core.redis_client.get_redis_client", lambda: red))
    return stack, eng, PumpFlipTrade, A


def _snap(eng, Row):
    from sqlalchemy.orm import Session
    with Session(eng) as db:
        return sorted((r.mode, int(r.entry_ts), r.status, str(r.exit_price), str(r.roi_pct)) for r in db.query(Row).all())


@settings(max_examples=40, deadline=None)
@given(st.sampled_from(["SHORT", "LONG"]),
       st.lists(st.floats(0.85, 1.15, allow_nan=False), min_size=4, max_size=40),
       st.lists(st.integers(1, 40), min_size=1, max_size=4),
       st.one_of(st.none(), st.integers(1, 40)))
@example("SHORT", [1.144500716449262, 1.15, 1.15, 1.15, 1.15], [5], 5)   # 저장 -150.0012 · 재계산 -150.0013 (반올림 경계)
def test_worker_state_invariants(side, rs, run_hours, close_h):
    state = {"now": T0, "rows": []}
    rows = [{"t": T0 - (240 - k) * H1, "o": 100.0, "h": 100.0, "l": 100.0, "c": 100.0, "qv": 10.0} for k in range(240)]
    c = 100.0
    for k, r in enumerate(rs):
        o, c = c, c * r
        rows.append({"t": T0 + k * H1, "o": o, "h": max(o, c), "l": min(o, c), "c": c, "qv": 10.0 + 50 * abs(r - 1)})
    state["rows"] = rows
    tp, sl = (Decimal("87.5"), Decimal("125")) if side == "SHORT" else (Decimal("130"), Decimal("85"))
    stack, eng, Row, A = _env(state)
    from sqlalchemy.orm import Session
    # 추가와 청산이 한 번의 실행에서 일어나면 워커는 저장 전 진입가(소수 13자리)로, 이 시험은 DB 가 소수 10자리로
    # 반올림한 진입가로 ROI 를 낸다. 차이는 1e-9 미만이지만 ROI 는 소수 4자리로 반올림돼 저장되므로 경계에 걸리면
    # 딱 한 눈금 갈린다. 그래서 허용 오차 = ROI 컬럼 한 눈금(+ float 여유) — 두 눈금부터는 실패한다.
    roi_tol = 10.0 ** -Row.__table__.c.roi_pct.type.scale + 1e-9
    with stack:
        with Session(eng) as db:
            db.add(Row(mode="shadow", symbol="XUSDT", side=side, signal_ts=T0 - 8 * H1, entry_ts=T0, entry_price=Decimal("100"),
                       sl_price=sl, tp_price=tp, hi7=Decimal("104"), status="OPEN",
                       opened_at=datetime.fromtimestamp(T0 / 1000, timezone.utc)))
            db.commit()
        closed_ms = None
        for h in sorted(run_hours):
            state["now"] = T0 + h * H1
            if close_h is not None and close_h <= h and closed_ms is None:
                closed_ms = T0 + close_h * H1
                px = rows[240 + min(close_h, len(rs)) - 1]["c"]
                with Session(eng) as db:
                    b = db.query(Row).filter(Row.mode == "shadow").one()
                    b.status, b.exit_price, b.exit_reason = "CLOSED", Decimal(str(px)), "손절"
                    b.closed_at = datetime.fromtimestamp(closed_ms / 1000, timezone.utc)
                    db.commit()
            A.run_pump_flip_add_once()
            s1 = _snap(eng, Row)
            A.run_pump_flip_add_once()
            assert _snap(eng, Row) == s1                                     # 멱등
            with Session(eng) as db:
                b = db.query(Row).filter(Row.mode == "shadow").one()
                for m in ("add4h", "pyr4h", "cut4h"):
                    assert db.query(Row).filter(Row.mode == m).count() <= 1
                if side == "LONG":
                    assert db.query(Row).filter(Row.mode == "add4h").count() == 0
                if b.status == "CLOSED":
                    for a in db.query(Row).filter(Row.mode.in_(("add4h", "pyr4h"))).all():
                        assert a.status == "CLOSED" and int(a.entry_ts) <= closed_ms
                        assert float(a.roi_pct) == pytest.approx(
                            PF.roi_pct(side, float(a.entry_price), float(b.exit_price), 2), abs=roi_tol)
                    for x in db.query(Row).filter(Row.mode == "cut4h").all():
                        assert x.closed_at.replace(tzinfo=timezone.utc).timestamp() * 1000 <= closed_ms
