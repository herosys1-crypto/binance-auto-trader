"""Fix 519 — 인스턴스 추가 계산기(add_scenario·parse_amounts·/scenario) + 보유 포지션 상황 변화 텔레그램 워커."""
from __future__ import annotations

import json
from decimal import Decimal

import pytest

from app.services import position_risk as PR


def test_add_scenario_hand_calc_long():
    # 평단 10 · 수량 100 · 청산 6 → 유효 증거금 400. 지금 8 에서 200 USDT ×2배 추가 → 50개
    x = PR.add_scenario("LONG", 8.0, 10.0, 100.0, 6.0, 2, 200.0, tp1_roi=35)
    assert x["qty"] == pytest.approx(150) and x["avg"] == pytest.approx((1000 + 400) / 150)
    assert x["risk_margin"] == pytest.approx(600)
    assert x["liq"] == pytest.approx(x["avg"] - 600 / 150)
    assert x["tp1"] == pytest.approx(x["avg"] * 1.175) and x["be"] == pytest.approx(x["avg"] * 1.001)
    assert x["upnl"] == pytest.approx(-200)


def test_add_zero_keeps_position_and_short_mirror():
    x = PR.add_scenario("LONG", 8.0, 10.0, 100.0, 6.0, 2, 0.0)
    assert x["avg"] == pytest.approx(10) and x["liq"] == pytest.approx(6) and x["risk_margin"] == pytest.approx(400)
    y = PR.add_scenario("SHORT", 12.0, 10.0, 100.0, 14.0, 2, 0.0)
    assert y["avg"] == pytest.approx(10) and y["liq"] == pytest.approx(14)
    assert y["be"] < y["avg"] and y["tp1"] < y["avg"]


def test_bad_inputs_and_low_lev_long_zero_liq():
    assert PR.add_scenario("LONG", 8, 10, 100, 11, 2, 100) is None              # 청산가가 평단 위 = 증거금 음수
    assert PR.add_scenario("SHORT", 8, 10, 100, 0, 2, 100) is None              # SHORT 는 청산가 필요
    assert PR.add_scenario("LONG", 8, 10, 100, None, 2, 100) is None
    for bad in (-1, float("nan"), float("inf")):
        assert PR.add_scenario("LONG", 8, 10, 100, 6, 2, bad) is None
    z = PR.add_scenario("LONG", 8, 10, 100, 0, 1, 100)                           # 1배 격리 LONG: 거래소 청산가 0
    assert z is not None and z["risk_margin"] == pytest.approx(1100)
    assert PR.add_scenario("LONG", 1e-300, 1e300, 1e300, 0, 125, 1e6) is None    # 오버플로 → 계산 불가


def test_parse_amounts():
    assert PR.parse_amounts(None) == [2000.0, 5000.0, 10000.0]
    assert PR.parse_amounts("3000, 1000,abc,-5,1000") == [1000.0, 3000.0]
    assert PR.parse_amounts("[500, 2e7, 100, 200, 300, 400]") == [100.0, 200.0, 300.0, 400.0]
    assert PR.parse_amounts("nan,inf") == [2000.0, 5000.0, 10000.0]


# ─── 워커 ───
H1 = 3_600_000


def _rows(now, closes):
    """closes = 마감 봉 종가 목록(시간순) + 진행 중 봉 1개를 덧붙인 바이낸스 형식."""
    start = now // H1 * H1 - len(closes) * H1
    out = [[start + i * H1, c, c * 1.001, c * 0.999, c, 0, 0, 0] for i, c in enumerate(closes)]
    out.append([start + len(closes) * H1, closes[-1], closes[-1], closes[-1], closes[-1], 0, 0, 0])
    return out


@pytest.fixture()
def env(monkeypatch):
    from sqlalchemy import BigInteger, create_engine
    from sqlalchemy.dialects.postgresql import JSONB
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import sessionmaker
    from app.models.strategy_instance import StrategyInstance
    from app.models.strategy_stage_plan import StrategyStagePlan
    from app.models.strategy_template import StrategyTemplate
    from app.models.system_setting import SystemSetting
    import app.integrations.binance.client as C
    from app.workers import posrisk_alert_worker as PW
    from app.workers import pump_flip_worker as W

    @compiles(BigInteger, "sqlite")
    def _bi(t, c, **kw):   # noqa: ANN001
        return "INTEGER"

    @compiles(JSONB, "sqlite")
    def _jb(t, c, **kw):   # noqa: ANN001
        return "JSON"
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    for T in (StrategyTemplate, StrategyInstance, StrategyStagePlan, SystemSetting):
        T.__table__.create(eng)
    SL = sessionmaker(eng, future=True)
    with SL() as db:
        db.add(StrategyInstance(id=7, user_id=1, exchange_account_id=1, strategy_template_id=1, symbol_id=1, symbol="AAAUSDT", side="LONG",
                                start_price=Decimal("10"), leverage=2, total_capital=Decimal("100"), current_stage=1,
                                avg_entry_price=Decimal("12"), current_position_qty=Decimal("50"), liquidation_price=Decimal("7"),
                                status="STAGE1_OPEN", force_sl_enabled_override=False))
        db.commit()
    now = 1_796_600_000_000 // H1 * H1 + 600_000
    st = {"closes": [10.0] * 720, "calls": 0, "ban": 0, "sent": [], "fail": False}

    class BC:
        def __init__(self, **kw):
            pass

        def get_klines(self, symbol, interval, limit, start_time=None):
            st["calls"] += 1
            return _rows(now, st["closes"])
    store: dict = {}

    class R:
        def get(self, k):
            return store.get(k)

        def setex(self, k, ttl, v):
            store[k] = v

    class NS:
        def __init__(self, db):
            pass

        def send_system_alert(self, title, body):
            st["sent"].append(body)
            return type("N", (), {"send_status": "FAILED" if st["fail"] else "SENT"})()
    monkeypatch.setattr(PW, "SessionLocal", SL)
    monkeypatch.setattr(C, "BinanceClient", BC)
    monkeypatch.setattr(C, "get_ip_ban_remaining_sec", lambda: st["ban"])
    monkeypatch.setattr(W, "_now_ms", lambda: now)
    monkeypatch.setattr("app.core.redis_client.get_redis_client", lambda: R())
    monkeypatch.setattr("app.services.mark_price_cache.get_mark_prices_bulk", lambda syms: {})
    monkeypatch.setattr("app.services.notification_service.NotificationService", NS)
    return PW, st, store


def test_worker_first_silent_change_once_fail_retries(env):
    PW, st, store = env
    s1 = PW.run_posrisk_alert_once()
    assert s1["held"] == 1 and st["sent"] == [] and "posrisk:alert:7" in store          # 처음 = 저장만
    PW.run_posrisk_alert_once()
    assert st["sent"] == []                                                              # 그대로 = 알림 없음
    st["closes"] = st["closes"][:-1] + [8.0]                                             # 30일 최저 이탈 + EMA 아래로
    st["fail"] = True
    s3 = PW.run_posrisk_alert_once()
    assert s3["sent"] is False and len(st["sent"]) == 1
    assert json.loads(store["posrisk:alert:7"])["lo"] is False                           # 실패 → 상태 그대로
    st["fail"] = False
    PW.run_posrisk_alert_once()
    assert len(st["sent"]) == 2 and "30일 최저" in st["sent"][-1]
    assert "#7 AAAUSDT LONG" in st["sent"][-1] and "추가 없음" in st["sent"][-1]
    PW.run_posrisk_alert_once()
    assert len(st["sent"]) == 2                                                          # 같은 상태 반복 = 무알림


def test_worker_ip_ban_and_off(env):
    PW, st, store = env
    st["ban"] = 60
    assert PW.run_posrisk_alert_once()["skipped"] == "ip_ban" and st["calls"] == 0
    st["ban"] = 0
    from app.models.system_setting import SystemSetting
    with PW.SessionLocal() as db:
        db.add(SystemSetting(key="posrisk_alert_mode", value="off"))
        db.commit()
    assert PW.run_posrisk_alert_once()["skipped"] == "off" and st["calls"] == 0


def test_chart_state_gap_and_flags():
    from app.workers.posrisk_alert_worker import chart_state, events
    base = 1_796_000_000_000 // (4 * H1) * (4 * H1)
    rows = [{"t": base + i * H1, "o": 10, "h": 10.01, "l": 9.99, "c": 10.0} for i in range(720)]
    rows[-1] = dict(rows[-1], c=12.0)
    cs = chart_state(rows)
    assert cs["hi"] and not cs["lo"] and cs["e20"] and cs["e50"]
    gap = rows[:300] + rows[301:]
    assert chart_state(gap) is None
    assert events(None, cs) == []
    ev = events({**cs, "hi": False, "e20": False, "danger": "보통"}, {**cs, "danger": "주의", "near": True})
    assert any("30일 최고" in e for e in ev) and any("EMA20" in e for e in ev)
    assert any("보통 → 주의" in e for e in ev) and any("강제청산" in e for e in ev)


def test_scenario_api_owner_only(env, monkeypatch):
    PW, st, store = env
    from app.api.v1 import strategy_activity as SA
    monkeypatch.setattr("app.services.mark_price_cache.get_mark_prices_bulk", lambda syms: {"AAAUSDT": Decimal("10")})
    with PW.SessionLocal() as db:
        ok = SA.add_scenario_api(id=7, add=1000.0, db=db, user_id=1)
        assert ok["ok"] and ok["px"] == 10 and ok["scen"]["qty"] == pytest.approx(250)
        assert SA.add_scenario_api(id=7, add=1000.0, db=db, user_id=2)["ok"] is False      # 남의 인스턴스


def test_long_message_split(env, monkeypatch):
    PW, st, store = env
    monkeypatch.setattr(PW, "MSG_LIMIT", 300)
    PW.run_posrisk_alert_once()
    st["closes"] = st["closes"][:-1] + [8.0]
    with PW.SessionLocal() as db:                      # 같은 사건 2종목 → 300자 한도면 2통
        from app.models.strategy_instance import StrategyInstance
        s = db.get(StrategyInstance, 7)
        db.add(StrategyInstance(id=8, user_id=1, exchange_account_id=1, strategy_template_id=1, symbol_id=1, symbol="AAAUSDT", side="LONG",
                                start_price=s.start_price, leverage=2, total_capital=s.total_capital, current_stage=1,
                                avg_entry_price=s.avg_entry_price, current_position_qty=s.current_position_qty,
                                liquidation_price=s.liquidation_price, status="STAGE1_OPEN", force_sl_enabled_override=False))
        db.commit()
    store["posrisk:alert:8"] = store["posrisk:alert:7"]
    PW.run_posrisk_alert_once()
    assert len(st["sent"]) == 2 and all(len(b) < 600 for b in st["sent"])
