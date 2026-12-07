"""Fix 518 — 인스턴스 위험 막대(유리 목표 vs 불리 한계 먼저 닿을 확률) + 추가·청산 가격 칸 + 차트 표시."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.services import position_risk as PR


def test_live_examples_match_hand_calc():
    # STRK SHORT 12/07: 현재 0.05947 · 익절 0.05697125 · 손절 0.074409
    lv = PR.levels_for("SHORT", 0.05947, 0.06557, 2, tp1_roi=25, force_sl_on=True, force_sl_roi=28.56, liq=0.09734873,
                       next_stages=[], pf_tp=0.05697125, pf_sl=0.074409)
    assert [x["name"] for x in lv][:2] == ["익절", "손절"]
    r = PR.risk_for("SHORT", 0.05947, lv)
    assert r["fav"]["name"] == "익절" and r["adv"]["name"] == "손절" and r["p_fav"] == pytest.approx(83.9, abs=0.1)
    # 2Z LONG: 손절 없음 → 불리 한계 = 강제청산, TP1 35% ROI·2배 = 평단 +17.5%
    lv = PR.levels_for("LONG", 0.01279, 0.02172938, 2, tp1_roi=35, force_sl_on=False, force_sl_roi=0, liq=0.00654933, next_stages=[])
    r = PR.risk_for("LONG", 0.01279, lv)
    assert r["fav"]["price"] == pytest.approx(0.02172938 * 1.175) and r["adv"]["name"] == "강제청산"
    assert r["p_fav"] == pytest.approx(49.2, abs=0.1) and r["danger"] == "주의"


def test_levels_add_stage_and_passed_levels_dropped():
    lv = PR.levels_for("LONG", 100, 102, 2, tp1_roi=None, force_sl_on=True, force_sl_roi=10, liq=60,
                       next_stages=[(2, 95.0), (3, None)])
    names = [x["name"] for x in lv]
    assert "2단계 추가" in names and "TP1 +15%" in names and "강제손절 −10%" in names
    lv = PR.levels_for("LONG", 100, 50, 2, tp1_roi=15, force_sl_on=False, force_sl_roi=None, liq=30, next_stages=[])
    assert all(x["kind"] != "fav" for x in lv)                                   # TP1(57.5) 은 이미 지나감 → 버림
    assert PR.risk_for("LONG", 100, lv) is None


def test_bad_inputs_none():
    assert PR.p_up_first(0, 1, 0.5) is None and PR.p_up_first(1, 0.9, 0.5) is None and PR.p_up_first(1, 2, 1.2) is None
    assert PR.chart_flags([]) is None


def test_api_position_risks_sqlite(monkeypatch):
    from sqlalchemy import BigInteger, create_engine
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import Session
    from app.api.v1 import strategy_activity as SA
    from app.models.strategy_instance import StrategyInstance
    from app.models.strategy_stage_plan import StrategyStagePlan
    from app.models.strategy_template import StrategyTemplate
    import app.integrations.binance.client as C

    from sqlalchemy.dialects.postgresql import JSONB

    @compiles(BigInteger, "sqlite")
    def _bi(t, c, **kw):   # noqa: ANN001
        return "INTEGER"

    @compiles(JSONB, "sqlite")
    def _jb(t, c, **kw):   # noqa: ANN001
        return "JSON"
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    for T in (StrategyTemplate, StrategyInstance, StrategyStagePlan):
        T.__table__.create(eng)
    H1 = PR.H1
    now = 1_796_600_000_000 // H1 * H1
    rows = [[now - (720 - i) * H1, 10, 10.2, 9.8, 10 + (i % 5) * 0.01, 0, 0, 100] for i in range(720)]

    class BC:
        def __init__(self, **kw):
            pass

        def get_klines(self, symbol, interval, limit, start_time=None):
            return rows
    store = {}

    class R:
        def get(self, k):
            return store.get(k)

        def setex(self, k, ttl, v):
            store[k] = v
    monkeypatch.setattr(C, "BinanceClient", BC)
    monkeypatch.setattr(C, "get_ip_ban_remaining_sec", lambda: 0)
    monkeypatch.setattr("app.core.redis_client.get_redis_client", lambda: R())
    monkeypatch.setattr("app.services.mark_price_cache.get_mark_prices_bulk", lambda syms: {"AAAUSDT": Decimal("9")})
    with Session(eng) as db:
        # 템플릿 행 없음 → 가족 판정 None(사람 전략과 같음)
        si = StrategyInstance(id=5, user_id=1, exchange_account_id=1, strategy_template_id=1, symbol_id=1, symbol="AAAUSDT", side="LONG",
                              start_price=Decimal("10"), leverage=2, total_capital=Decimal("100"), current_stage=1,
                              avg_entry_price=Decimal("10"), current_position_qty=Decimal("5"), liquidation_price=Decimal("5"),
                              status="STAGE1_OPEN", force_sl_enabled_override=False)
        db.add(si)
        db.add(StrategyStagePlan(strategy_instance_id=5, stage_no=2, side="LONG", trigger_mode="PRICE", trigger_price=Decimal("8.5"),
                                 planned_capital=Decimal("50"), is_enabled=True, is_triggered=False))
        db.commit()
        out = SA.position_risks(db, [5])
    k = out["5"]
    assert k["px"] == 9 and k["px_src"] == "mark" and k["roi"] == pytest.approx(-20.0)
    names = [x["name"] for x in k["levels"]]
    assert names[0] == "2단계 추가" and "TP1 +15%" in names and "강제청산" in names
    assert k["risk"]["fav"]["name"] == "TP1 +15%" and k["risk"]["adv"]["name"] == "강제청산"
    assert k["chart"] is not None and "posrisk:chart2:AAAUSDT" in store


def test_tiny_distance_level_kept():
    lv = PR.levels_for("LONG", 100.0, 99.0, 2, tp1_roi=None, force_sl_on=False, force_sl_roi=None, liq=99.996,
                       next_stages=[], pf_tp=100.004, pf_sl=None)
    assert {x["name"] for x in lv} == {"익절", "강제청산"}                          # 0.004% 거리도 버리지 않는다
    assert PR.risk_for("LONG", 100.0, lv) is not None
