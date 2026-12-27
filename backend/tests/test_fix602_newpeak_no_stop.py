"""Fix 602 — 새 최고점 사다리 「손절 없이 들고 가기」."""
from decimal import Decimal as D
from types import SimpleNamespace as NS

import pytest

from app.models.strategy_instance import StrategyInstance as SI
from app.services import newpeak_ladder as L
from app.services import newpeak_live as N
from app.services import risk_service as RS
from tests.test_fix599_newpeak_live import ON, T0, env, peak_then_turn  # noqa: F401

BARE = {**ON, "npl_no_stop": "1"}


def _si(env, i=1):
    with env.S() as db:
        x = db.get(SI, i)
        return NS(on=x.force_sl_enabled_override, roi=x.force_sl_roi_override, meta=x.entry_signal_meta, tp=float(x.tp1_pct_override), qty=float(x.current_position_qty), avg=float(x.avg_entry_price))


def test_holds_through_all_four_stages_then_hands_over(env):
    env.put(**BARE); env.signal(); env.run()
    assert (_si(env).on, _si(env).roi) == (False, None) and "손절 없음" in env.tg[-1]
    for k, (hi, c) in enumerate(((140, 130), (175, 170), (230, 220))):
        peak_then_turn(env, T0 + (2 + 4 * k) * L.H4, hi, c); env.run(); env.run()
    r = env.rows()
    assert [x.stage for x in r] == [1, 2, 3, 4] and all(x.status == "OPEN" and x.instance_id == 1 for x in r)     # 포지션 하나에 계속 더한다
    assert env.added == [300, 1200, 2400] and env.started == [1] and _si(env).on is False and _si(env).tp >= 20     # 익절은 남아 있다
    say = [t for t in env.tg if "직접 관리" in t]
    assert len(say) == 1 and "4단계까지" in say[0]
    env.run(); assert env.added == [300, 1200, 2400] and len([t for t in env.tg if "직접 관리" in t]) == 1


def test_switching_on_later_frees_the_open_position_once(env):
    env.put(**ON); env.signal(); env.run()
    assert (_si(env).on, _si(env).roi) == (True, 25)
    env.put(npl_no_stop="1"); env.run()
    assert (_si(env).on, _si(env).roi, _si(env).meta["no_stop"], _si(env).meta["stage"]) == (False, None, True, 1) and "손절을 껐습니다" in env.tg[-1]
    with env.S() as db:                                                             # 사람이 이 포지션만 손절을 다시 켰다 → 되돌리지 않는다
        x = db.get(SI, 1); x.force_sl_enabled_override, x.force_sl_roi_override = True, D(30); db.commit()
    n = len(env.tg); env.run()
    assert (_si(env).on, _si(env).roi, len(env.tg)) == (True, 30, n)


def test_applies_even_when_new_entries_are_off_and_not_while_closing(env):
    env.put(**ON); env.signal(); env.run()
    with env.S() as db:
        db.get(SI, 1).status = "STOPPING"; db.commit()
    env.put(npl_mode="off", npl_no_stop="1"); env.run()
    assert _si(env).on is True
    with env.S() as db:
        db.get(SI, 1).status = "STAGE1_OPEN"; db.commit()
    env.run(); assert _si(env).on is False


def test_switching_off_does_not_arm_a_stop_on_an_open_loser(env):
    env.put(**BARE); env.signal(); env.run(); env.put(npl_no_stop="0"); env.run()
    assert (_si(env).on, _si(env).roi) == (False, None)


@pytest.mark.parametrize("v", ["yes", "", "  ", "2"])
def test_bad_value_means_no_orders(env, v):
    env.put(**{**ON, "npl_no_stop": v}); env.signal()
    assert env.run()["ok"] is False and not env.started


def test_exchange_liquidation_ends_the_cycle(env):
    env.put(**BARE); env.signal(); env.run(); env.close(-99, False); env.run()
    assert env.rows()[0].over and env.rows()[0].exit_reason != "손절"
    peak_then_turn(env, T0 + 2 * L.H4, 240, 230); env.run(); env.run(); assert env.started == [1]


def test_human_off_button_does_not_break_adding_a_stage(env):
    """화면에서 그 포지션만 「강제 청산 끔」을 눌러도 다음 단계 확정이 멈추지 않는다."""
    env.put(**ON); env.signal(); env.run()
    with env.S() as db:
        x = db.get(SI, 1); x.force_sl_enabled_override, x.force_sl_roi_override = False, None; db.commit()
    peak_then_turn(env, T0 + 2 * L.H4, 140, 130); out = env.run(); env.run()
    assert not out.get("errors") and env.rows()[1].status == "OPEN" and env.added == [300]


@pytest.mark.parametrize("signal,on,stops", [("npl", False, False), ("npl", True, True), ("npl", None, True), ("pumpflip", False, True), (None, False, True)])
def test_last_resort_stop_is_skipped_only_for_this_family(monkeypatch, signal, on, stops):
    import app.services.mark_price_cache as mpc
    monkeypatch.setattr(mpc, "get_mark_price", lambda s: D("195"))                   # 평단 100 → −95%
    si = NS(id=1, symbol="X", side="SHORT", leverage=1, current_stage=1, avg_entry_price=D(100), strategy_template_id=1, entry_signal=signal, force_sl_enabled_override=on, force_sl_roi_override=None,
            realized_pnl=D(0), unrealized_pnl=D(0), current_position_qty=D(-1), capital_management_mode="fixed", total_capital=D(100))
    rs = RS.RiskService.__new__(RS.RiskService)
    rs.strategy_repo = NS(get_strategy=lambda i: si); rs.position_repo = NS(latest_by_strategy=lambda i: None)
    rs.db = NS(get=lambda *a: NS(stop_loss_percent_of_capital=D(90), stages_config={"capitals": [100.0], "stages_count": 1}, stage1_capital=D(100)), add=lambda x: None, flush=lambda: None)
    for k, v in {"_get_total_stages": lambda s: 1, "_stage_gate_exempt": lambda s: (True, "x"), "_margin_added_hold": lambda *a: False, "_margin_follow": lambda *a: RS._SMF.FollowResult(False, D(90), False, D(0), "x")}.items():
        monkeypatch.setattr(rs, k, v, raising=False)
    assert rs.evaluate_stop_loss(1) is stops


def test_control_room_shows_the_switch():
    from app.services import auto_control as AC
    ps = AC.panels(); p = ps["npl"] if isinstance(ps, dict) else next(x for x in ps if x.fam == "npl")
    c = next(x for x in p.ctls if x.key == N.S_NOSTOP)
    assert (c.kind, c.default) == ("switch", "1")


def test_owner_defaults_need_50_percent_and_carry_no_stop(env):
    """12/28 사장님 — 따로 넣은 값이 없으면 100/300/1,200/2,400 · 간격 50% · 손절 없음."""
    env.put(npl_mode="on", npl_loss_breaker_usdt="5000"); env.signal(); env.run()
    assert (_si(env).on, _si(env).roi) == (False, None)
    peak_then_turn(env, T0 + 2 * L.H4, 160, 149.9); env.run(); env.run(); assert env.added == []
    price = 150.0
    for k, usdt in enumerate((300, 1200, 2400)):
        peak_then_turn(env, T0 + (6 + 4 * k) * L.H4, price * 1.1, price); env.run(); env.run()
        assert env.added[-1] == usdt
        price *= 1.5
    assert _si(env).on is False and all(x.instance_id == 1 for x in env.rows())
