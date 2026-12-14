"""Fix 548 — 엔진 전체 흐름: 1번·3번은 손실 −58% 에서 첫 증거금의 절반을 한 번 더하고, 합친 증거금 −60% 에서 손절, ROI 25% 부터 25%씩 익절."""
from datetime import datetime, timezone
from decimal import Decimal as D

import pytest

from app.integrations.binance.client import BinanceAPIError
from app.models.risk_event import RiskEvent
from app.models.strategy_instance import StrategyInstance as SI
from app.models.strategy_stage_plan import StrategyStagePlan
from app.services import pump_flip_extend as X
from app.services import pump_flip_live as L
from app.services.execution_service import ExecutionService
from app.services.tp_sl_orchestrator import TPSLOrchestratorService

FAM = {"pumpflip": L.FAM_4H, "pumpflipi4": L.FAM_I4}


@pytest.fixture
def eng(db_session, make_template, make_strategy, make_position, fake_redis, fake_binance, fake_trade_client, monkeypatch):
    """평단 50,000 · 2배 · 증거금 1,000 → 수량 0.04. 주문이 나가면 가짜 거래소 포지션이 그만큼 바뀐다."""
    class E:
        mark, orders, settings, fail, lag = 50000.0, fake_trade_client.placed_orders, {}, None, False
        qty, avg, liq = D("0.04"), D("50000"), D("0")
    e = E(); e.settings = {"pumpflip_mode": "on", "pumpflip_margin_usdt": "1000", "pumpflip_loss_breaker_usdt": "1500", "pumpflipi4_mode": "on",
                           "pumpflipi4_margin_usdt": "1000", "pumpflipi4_loss_breaker_usdt": "1200"}
    monkeypatch.setattr(L, "_s", lambda db, k: e.settings.get(k))
    monkeypatch.setattr(ExecutionService, "_fetch_current_mark_price", lambda self, s: D(str(e.mark)))
    monkeypatch.setattr(ExecutionService, "ensure_isolated_margin", lambda self, s: None)
    monkeypatch.setattr(ExecutionService, "_preflight_entry_market_check", lambda self, *a, **k: None)
    monkeypatch.setattr("app.services.mark_price_cache.get_mark_price", lambda s: D(str(e.mark)))
    monkeypatch.setattr("app.services.execution_service.BinanceClient", fake_binance)          # 실제 테스트넷으로 나가지 않게
    monkeypatch.setattr("app.integrations.binance.client.get_ip_ban_remaining_sec", lambda: 0)
    real = fake_trade_client.place_market_order

    def sync():
        fake_binance.set_position("XYZUSDT", position_amt=str(-e.qty), entry_price=str(e.avg), mark_price=str(e.mark), liquidation_price=str(e.liq), position_side="SHORT")

    def order(self, **k):
        if k["side"] == "SELL" and e.fail:
            raise e.fail
        out, q, p = real(self, **k), D(str(k["quantity"])), D(str(e.mark))
        if k["side"] == "SELL":
            if not e.lag:
                e.avg = (e.avg * e.qty + p * q) / (e.qty + q); e.qty += q
        else:
            e.qty -= q
        sync(); return out
    monkeypatch.setattr(fake_trade_client, "place_market_order", order)
    monkeypatch.setattr(fake_binance, "place_order", lambda self, p: order(fake_trade_client(), symbol=p["symbol"], side=p["side"], position_side=p["positionSide"], quantity=p["quantity"],
                                                                           new_client_order_id=p["newClientOrderId"]), raising=False)
    monkeypatch.setattr(ExecutionService, "ENTRY_VERIFY_DELAY_SECONDS", 0)

    def make(signal="pumpflip", first=1000, ext=True, lev=2, **kw):
        fam = FAM.get(signal, L.FAM_4HX)
        t = L.template_kwargs("XYZUSDT", "SHORT", first, datetime(2026, 12, 15, tzinfo=timezone.utc), fam)
        tpl = make_template(**{k: v for k, v in t.items() if k.startswith("tp") or k in ("stages_config", "stop_loss_percent_of_capital")}); tpl.strategy_type = fam.stype
        e.qty = D(first) * lev / D(50000)
        s = make_strategy(symbol_str="XYZUSDT", side="SHORT", status="STAGE1_OPEN", current_position_qty=-e.qty, avg_entry_price=D("50000"), leverage=lev, template=tpl, current_stage=1)
        s.total_capital, s.entry_signal, s.entry_origin = D(first), signal, fam.origin
        s.tp1_pct_override, s.force_sl_enabled_override, s.force_sl_roi_override, s.trailing_retrace_pct = D("25"), True, D("60"), D("5")
        s.entry_signal_meta = {"fix": "x", **({"ext": X.meta_for(L.extend_params(None, L.FAM_4H))} if ext else {})}
        for k, v in kw.items():
            setattr(s, k, v)
        db_session.add(StrategyStagePlan(strategy_instance_id=s.id, stage_no=1, side="SHORT", trigger_mode="IMMEDIATE", planned_capital=D(first), is_triggered=True))
        from app.models.order import Order
        db_session.add(Order(strategy_instance_id=s.id, stage_no=1, purpose="ENTRY", symbol="XYZUSDT", side="SELL", position_side="SHORT", order_type="MARKET", client_order_id="e1",
                             orig_qty=e.qty, executed_qty=0, status="NEW"))
        db_session.commit(); e.sid = s.id; sync()
        return s

    def tick(mark):
        e.mark = mark; n = len(e.orders); sync()
        make_position(db_session.get(SI, e.sid), mark_price=D(str(mark)))
        TPSLOrchestratorService(db_session, api_key="enc:a", api_secret="enc:b", is_testnet=True).run_for_strategy(e.sid)
        db_session.expire_all()
        return [(o["side"], D(o["quantity"])) for o in e.orders[n:]]
    e.make, e.tick, e.si = make, tick, lambda: db_session.get(SI, e.sid)
    e.events = lambda: [x.event_type for x in db_session.query(RiskEvent).filter(RiskEvent.strategy_instance_id == e.sid) if x.event_type.startswith("PUMP_EXT")]
    e.db = db_session
    return e


@pytest.mark.parametrize("signal", ["pumpflip", "pumpflipi4"])
def test_extend_once_then_combined_stop(eng, signal):
    eng.make(signal)
    assert eng.tick(64400) == []                                                        # −57.6%
    got = eng.tick(64500)                                                              # −58% → 500 × 2배 ÷ 64,500
    assert len(got) == 1 and got[0][0] == "SELL" and float(got[0][1]) == pytest.approx(1000 / 64500, rel=0.07)
    s = eng.si()
    assert s.entry_signal_meta["ext"]["state"] == "done" and s.total_capital == 1500 and s.status == "STAGE1_OPEN" and s.force_sl_roi_override == 60
    assert float(s.avg_entry_price) == pytest.approx(float(eng.avg)) and abs(s.current_position_qty) == eng.qty and eng.events() == ["PUMP_EXTENDED"]
    avg = float(eng.avg)
    assert 53900 < avg < 54200
    assert eng.tick(65500) == [] and eng.tick(avg * 1.299) == []                          # 첫 증거금 기준이면 손절이지만 합친 증거금 기준은 아직 · 두 번 더하지 않는다
    q = eng.qty
    assert eng.tick(avg * 1.301) == [("BUY", q)] and eng.si().status != "STAGE1_OPEN"
    lost = float(q) * avg * 0.301                                                        # 합친 증거금(≈1,500)의 60% ≈ 900
    assert 860 < lost < 925


def test_extend_then_ladder_from_new_average(eng):
    eng.make(); eng.tick(64600); avg, q = float(eng.avg), eng.qty
    assert eng.tick(avg * 0.876) == []
    got = eng.tick(avg * 0.874)                                                          # 새 평단에서 ROI 25%
    assert len(got) == 1 and got[0][0] == "BUY" and float(got[0][1]) == pytest.approx(float(q) / 4, rel=0.1) and eng.si().status == "TP1_DONE_PARTIAL"


def test_no_extension_after_first_take_profit(eng):
    eng.make(); eng.tick(43700)
    assert eng.si().status == "TP1_DONE_PARTIAL"
    assert all(side == "BUY" for side, _ in eng.tick(64600))


@pytest.mark.parametrize("case", ["mode_off", "no_plan", "added_by_hand", "margin_added", "other_family", "gap", "other_side_position", "small_add_by_hand", "small_close_by_hand", "no_entry_record"])
def test_not_eligible_keeps_plain_stop(eng, case):
    kw = {"no_plan": {"ext": False}, "other_family": {"signal": "pumpflip4hx"}, "added_by_hand": {"total_capital": D("1300")}}.get(case, {})
    eng.make(**kw)
    if case == "mode_off":
        eng.settings["pumpflip_mode"] = "shadow"
    if case == "margin_added":
        eng.db.add(RiskEvent(strategy_instance_id=eng.sid, event_type="ADD_MARGIN_SUCCESS", severity="INFO", title="t", message="m", event_payload={"amount": "500", "amount_usdt": "500"})); eng.db.commit()
    if case in ("small_add_by_hand", "small_close_by_hand"):                              # 5% 만 손대도(검토 지적)
        eng.qty *= D("1.05") if "add" in case else D("0.95"); eng.si().current_position_qty = -eng.qty; eng.db.commit()
    if case == "no_entry_record":
        from app.models.order import Order
        eng.db.query(Order).delete(); eng.db.commit()
    if case == "other_side_position":
        eng.qty = D("0.09")                                                             # 거래소에 다른 물량이 섞여 있다
    if case != "gap":
        assert eng.tick(64600) == [] and eng.si().total_capital in (1000, 1300)
    got = eng.tick(68000 if case == "gap" else 65100)                                     # gap = 한 번에 −72% → 확장 한계(−70%) 밖이라 바로 손절
    assert [s for s, _ in got] == ([] if case == "margin_added" else ["BUY"]) and eng.events() == []


def test_gap_inside_limit_extends_instead_of_stopping(eng):
    eng.make()
    got = eng.tick(66000)                                                               # 15초 사이 −64% 로 건너뜀
    assert [s for s, _ in got] == ["SELL"] and eng.si().status == "STAGE1_OPEN"
    assert [s for s, _ in eng.tick(float(eng.avg) * 1.301)] == ["BUY"]


@pytest.mark.parametrize("err", [ValueError("돈 부족"), BinanceAPIError("margin", status_code=400, code=-2019)])
def test_rejected_order_retries_and_never_blocks_the_stop(eng, err):
    eng.make(); eng.fail = err
    assert eng.tick(64600) == [] and eng.si().entry_signal_meta["ext"]["state"] == "wait" and eng.events() == ["PUMP_EXTEND_FAILED"]
    assert eng.tick(64700) == [] and eng.events() == ["PUMP_EXTEND_FAILED"] and eng.si().entry_signal_meta["ext"]["tries"] == 2      # 알림은 한 번
    assert [s for s, _ in eng.tick(65100)] == ["BUY"] and eng.si().status != "STAGE1_OPEN"       # −60.4%: 거절되면 같은 회차에 손절


def test_rejected_then_accepted(eng):
    eng.make(); eng.fail = ValueError("x"); eng.tick(64600); eng.fail = None
    assert [s for s, _ in eng.tick(64600)] == ["SELL"] and eng.si().entry_signal_meta["ext"]["state"] == "done"


@pytest.mark.parametrize("err", [TimeoutError("?"), BinanceAPIError("unknown", status_code=503, code=-1007), None])
def test_unknown_result_never_orders_twice(eng, err, monkeypatch):
    """응답을 못 받았거나(오류) 주문은 됐는데 포지션이 아직 안 보임(None) → 60초만 기다리고, 다시 주문하지 않고, 손절은 산다."""
    eng.make(); eng.fail = err; eng.lag = err is None
    n0 = len(eng.tick(64600)); eng.fail = None
    assert n0 == (1 if err is None else 0) and eng.si().entry_signal_meta["ext"]["state"] == "sent"
    assert eng.tick(65100) == []                                                        # 확인하는 동안 옛 평단으로 닫지 않는다
    e = eng.si(); e.entry_signal_meta = {**e.entry_signal_meta, "ext": {**e.entry_signal_meta["ext"], "at": e.entry_signal_meta["ext"]["at"] - 61}}; eng.db.commit()
    assert [s for s, _ in eng.tick(65100)] == ["BUY"] and eng.si().entry_signal_meta["ext"]["state"] == "unknown" and eng.events() == ["PUMP_EXTEND_UNKNOWN"]


def test_late_fill_is_adopted(eng):
    """타임아웃이었지만 실제로는 체결 → 다음 회차에 새 평단으로 이어 간다."""
    eng.make(); eng.fail = TimeoutError("?"); eng.tick(64600)
    eng.fail = None; add = D("0.0155"); eng.avg = (eng.avg * eng.qty + D(64600) * add) / (eng.qty + add); eng.qty += add
    assert eng.tick(65100) == [] and eng.si().entry_signal_meta["ext"]["state"] == "done" and float(eng.si().avg_entry_price) == pytest.approx(float(eng.avg))


def test_copy_child_uses_its_own_scale(eng):
    eng.make(first=100)
    got = eng.tick(64600)
    assert len(got) == 1 and eng.si().total_capital == 150


def test_halt_allows_only_this_planned_add(eng, monkeypatch):
    """전면 중단 중 — 이 가족의 계획된 확장만 통과, 다른 자동 추가는 지금처럼 막힌다."""
    from app.services import auto_trading_halt as H
    s = eng.make(); ex = TPSLOrchestratorService(eng.db, api_key="enc:a", api_secret="enc:b", is_testnet=True).execution_service
    monkeypatch.setattr(H, "FORCE_HALT", None)
    from app.models.system_setting import SystemSetting
    eng.db.merge(SystemSetting(key="auto_trading_halt", value="1")); eng.db.commit()
    assert H.halt_enabled(eng.db)
    with pytest.raises(ValueError, match="중단"):
        ex.add_position_now(s.id, amount_usdt=D(500), order_type="MARKET", mode="preserve")
    assert [x for x, _ in eng.tick(64600)] == ["SELL"]
    eng.settings["pumpflip_mode"] = "off"
    with pytest.raises(ValueError, match="중단"):
        ex.add_position_now(s.id, amount_usdt=D(500), order_type="MARKET", mode="preserve", origin="pump_extend")
