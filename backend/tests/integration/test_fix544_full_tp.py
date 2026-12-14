"""(Fix 548 뒤 = 그 전에 열린 1배·전량 익절 인스턴스가 끝까지 그 방식으로 닫히는지)  Fix 544 — 엔진 전체 흐름: 지표 합의 가족은 ROI 16% 첫 익절에서 전량 · 다른 가족의 100 은 지금처럼 25 로 되돌린다 · 손절 ROI 80%."""
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.models.strategy_instance import StrategyInstance as SI
from app.services import pump_flip_live as L
from app.services.tp_sl_orchestrator import TPSLOrchestratorService


@pytest.fixture
def run(db_session, make_template, make_strategy, make_position, fake_redis, fake_binance, fake_trade_client):
    def _run(mark, stype="pump_flipi4", liq=None, signal="pumpflipi4", added=0, lev=2, tp="16", sl_roi="80"):
        kw = L.template_kwargs("BTCUSDT", "SHORT", 600, datetime(2026, 12, 15, tzinfo=timezone.utc), L.FAM_I4)
        kw["tp1_qty_ratio"] = 100
        tpl = make_template(**{k: v for k, v in kw.items() if k.startswith("tp") or k in ("stages_config", "stop_loss_percent_of_capital")})
        tpl.strategy_type = stype
        s = make_strategy(symbol_str="BTCUSDT", side="SHORT", status="STAGE1_OPEN", current_position_qty=Decimal("-0.5"),
                          avg_entry_price=Decimal("50000"), leverage=lev, template=tpl, current_stage=1)
        s.tp1_pct_override, s.force_sl_enabled_override, s.force_sl_roi_override = Decimal(tp), True, Decimal(sl_roi)
        s.trailing_retrace_pct, s.entry_signal, s.liquidation_price = Decimal("5"), signal, (Decimal(str(liq)) if liq else None)
        if added:
            from app.models.risk_event import RiskEvent
            db_session.add(RiskEvent(strategy_instance_id=s.id, event_type="ADD_MARGIN_SUCCESS", severity="INFO", title="t", message="m",
                                     event_payload={"amount": str(added), "amount_usdt": str(added)}))
        db_session.commit()
        make_position(s, mark_price=Decimal(str(mark)))
        fake_binance.set_position("BTCUSDT", position_amt="-0.5", entry_price="50000", mark_price=str(mark), position_side="SHORT")
        TPSLOrchestratorService(db_session, api_key="enc:a", api_secret="enc:b", is_testnet=True).run_for_strategy(s.id)
        db_session.expire_all()
        return [Decimal(o["quantity"]) for o in fake_trade_client.placed_orders], db_session.get(SI, s.id).status
    return _run


def test_tp1_closes_everything_at_8pct(run):
    assert run(46000) == ([Decimal("0.5")], "COMPLETED")


def test_nothing_before_tp_or_stop(run):
    assert run(46100) == ([], "STAGE1_OPEN")


def test_holds_at_39pct_up(run):
    assert run(69500) == ([], "STAGE1_OPEN")


def test_stop_at_40pct_up(run):
    q, status = run(70050)
    assert q == [Decimal("0.5")] and status != "STAGE1_OPEN"


def test_closes_before_exchange_liquidation(run):
    """펀딩비로 강제청산가가 +36% 까지 다가오면 그 3% 앞(65,960)에서 먼저 닫는다."""
    q, status = run(66000, liq=68000)
    assert q == [Decimal("0.5")] and status != "STAGE1_OPEN"


@pytest.mark.parametrize("kw", [dict(mark=65900, liq=68000), dict(mark=66000), dict(mark=66000, liq=68000, signal="pumpflip4hx"), dict(mark=54000, liq=54500)])
def test_guard_does_not_fire(run, kw):
    """가드선 전 · 청산가 없음 · 다른 가족 · 깨진 청산가(평단 +10% 안쪽)는 지금 손절선 그대로."""
    assert run(**kw) == ([], "STAGE1_OPEN")


def test_owner_added_margin_is_never_closed_by_us(run):
    """사람이 증거금을 추가한 인스턴스 = 우리 시스템은 닫지 않는다(Fix 492) — 청산가 앞 멈춤보다 우선 (심판 지적 확인)."""
    assert run(66000, liq=68000, added=500) == ([], "STAGE1_OPEN")


@pytest.mark.parametrize("mark,kw,want", [
    (43750, {}, "done"), (43800, {}, "open"), (79900, {}, "open"), (80050, {}, "stop"),                                  # 1배 · 익절 12.5% · 손절 60%
    (94900, dict(sl_roi="90"), "open"), (95050, dict(sl_roi="90"), "stop"), (91000, dict(sl_roi="90", liq=93500), "stop"),   # 손절 없음 = +90% · 청산가가 더 가까우면 3% 앞
    (90000, dict(sl_roi="90", liq=93500), "open")])
def test_1x_exits(run, mark, kw, want):
    """🪙 Fix 546."""
    q, status = run(mark, lev=1, tp="12.5", **{"sl_roi": "60", **kw})
    assert (q, status) == ([], "STAGE1_OPEN") if want == "open" else q == [Decimal("0.5")] and status != "STAGE1_OPEN" and (want != "done" or status == "COMPLETED")


@pytest.mark.parametrize("mark,want", [(45000, "done"), (45050, "open"), (79900, "open"), (80050, "stop")])
def test_first_strategy_1x_exits(run, mark, want):
    """🥇 Fix 547 1번: 가격 −10% 에서 전량 익절 · +60% 손절."""
    q, status = run(mark, stype="pump_flipg1", signal="pumpflip", lev=1, tp="10", sl_roi="60")
    assert (q, status) == ([], "STAGE1_OPEN") if want == "open" else q == [Decimal("0.5")] and status != "STAGE1_OPEN" and (want != "done" or status == "COMPLETED")


def test_other_family_safety_net_unchanged(run):
    assert run(46000, stype="pump_flip") == ([Decimal("0.125")], "TP1_DONE_PARTIAL")
