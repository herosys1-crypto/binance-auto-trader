"""👥 Fix 597 — 주 계정 가용 잔액이 모자라 전략 「생성」에서 거절되던 신호도 서브만 진입으로 이어진다 (2026-12-27 DIAUSDT 미진입).

가짜는 거래소뿐: 생성(StrategyService) · open_live · start_or_stop · spawn_solo 는 진짜 코드를 지난다.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models.strategy_instance import StrategyInstance as SI
from app.models.strategy_template import StrategyTemplate
from app.models.system_setting import SystemSetting
from app.services import copy_orders as CO
from app.services import copy_solo as S
from app.services import pump_flip_live as PL
from app.services.execution_service import PreflightCheckFailed
from app.services.strategy_service import MarginShortError, StrategyService
from tests.integration.test_strategy_capital_limits import _patch_binance_account

EV = {"type": "open", "side": "SHORT", "price": 0.16, "sl": 0.2, "tp": 0.12, "t": 1, "sig_t": 77}
OK = {"ok": True, "margin": 1000.0, "loss_limit": 1500.0, "max_concurrent": 3, "why": ""}


@pytest.fixture
def world(db_session, make_user, make_exchange_account, make_symbol, monkeypatch):
    db, calls = db_session, []
    monkeypatch.setattr("app.core.config.settings.allowed_symbols_csv", "", raising=False)
    monkeypatch.setattr("app.core.config.settings.max_strategy_capital_pct_of_balance", 100.0, raising=False)      # 운영 값
    u = make_user()
    main = make_exchange_account(user=u, api_key_enc="MAIN", is_testnet=False)
    subs = [make_exchange_account(user=u, api_key_enc=f"SUB{i}", is_testnet=False, copy_enabled=True, copy_capital_ratio=Decimal("0.5")) for i in range(2)]
    make_symbol("DIAUSDT")
    for k, v in ((CO.MODE_KEY, "on"), (S.S_MODE, "1"), ("auto_trading_halt", "0")):
        db.add(SystemSetting(key=k, value=v))
    db.commit()
    monkeypatch.setattr(PL, "_mainnet_account_id", lambda _db: main.id)
    real = StrategyService.create_strategy_instance
    monkeypatch.setattr(StrategyService, "create_strategy_instance", lambda self, **kw: real(self, **{**kw, "user_id": u.id}))      # open_live 는 user 1 고정
    w = SimpleNamespace(db=db, main=main, subs=subs, calls=calls, user=u, main_err=PreflightCheckFailed("가용 USDT 마진 부족"))

    class Exec:
        def __init__(self, _db, api_key, **kw):
            self.k, self.client = api_key, SimpleNamespace(get_position_risk=lambda symbol: [])

        def start_stage1(self, sid, origin="auto", force_market=True):
            calls.append(self.k)
            if self.k == "MAIN" and w.main_err:
                raise w.main_err
            c = db.get(SI, sid)
            c.status, c.current_stage = "STAGE1_OPEN_PENDING", 1
            db.commit()
    monkeypatch.setattr("app.services.execution_service.ExecutionService", Exec)
    w.avail = lambda v: _patch_binance_account(monkeypatch, available=v)
    w.run = lambda fam=PL.FAM_4H, p=OK: PL.open_live(db, "DIAUSDT", EV, {**p, "fam": fam.key}, now=datetime.now(timezone.utc), price_now=0.16, fam=fam)
    w.rows = lambda: db.execute(select(SI).order_by(SI.id)).scalars().all()
    return w


@pytest.mark.parametrize("avail", ["0", "479.78", "500", "999.99", "1015"])      # 앞의 넷이 예전엔 생성에서 끝났다
def test_subs_enter_whatever_the_main_balance(world, avail):
    world.avail(avail)
    ok, why = world.run()
    assert ok and why.startswith("주 계정 증거금 부족 — 서브만 진입"), why
    main, *kids = world.rows()
    assert world.calls == (["MAIN"] if avail == "1015" else []) + ["SUB0", "SUB1"]      # 생성에서 모자라면 주 계정 주문은 시도도 안 한다
    assert main.status == "STOPPED" and main.is_archived and main.exchange_account_id == world.main.id
    assert [(k.exchange_account_id, k.total_capital, k.status, S.is_solo(k)) for k in kids] == [
        (s.id, Decimal("500.00"), "STAGE1_OPEN_PENDING", True) for s in world.subs]
    assert all(k.entry_signal_meta["sig_t"] == 77 and k.force_sl_enabled_override and k.force_sl_roi_override == main.force_sl_roi_override for k in kids)


@pytest.mark.parametrize("avail", ["479.78", "999.99"])
def test_switch_off_refuses_as_before(world, avail):
    world.db.get(SystemSetting, S.S_MODE).value = "0"
    world.db.commit()
    world.avail(avail)
    ok, why = world.run()
    assert not ok and why.startswith("생성 거절: 💰") and world.rows() == [] and world.calls == []
    assert world.db.execute(select(StrategyTemplate)).scalars().all() == []


def test_other_families_are_refused_as_before(world):
    world.avail("479.78")
    for fam in [f for f in vars(PL).values() if isinstance(f, PL.LiveFam) and f.key != S.FAM_KEY]:
        ok, why = world.run(fam, {**OK, "sides": "BOTH"})
        assert not ok and world.rows() == [] and world.calls == [], (fam.key, why)


def test_enough_balance_main_enters_alone_here(world):
    world.avail("5000")
    world.main_err = None
    ok, why = world.run()
    assert ok and why.startswith("#") and world.calls == ["MAIN"]              # 보통 복제는 주문이 나간 뒤 다른 워커가 한다


def test_only_balance_checks_are_skipped(world, make_template, monkeypatch):
    """미뤄지는 것은 잔액 검사 둘뿐 — 심볼 제한 같은 다른 관문은 그대로 막는다."""
    world.avail("479.78")
    t = make_template(total_capital=Decimal("1000"))
    kw = dict(user_id=world.user.id, exchange_account_id=world.main.id, strategy_template_id=t.id, symbol="DIAUSDT", side="SHORT",
              start_price=Decimal("0.16"), leverage_override=2, entry_origin="auto_pumpflip")
    with pytest.raises(MarginShortError):
        StrategyService(world.db).create_strategy_instance(**kw)
    monkeypatch.setattr("app.core.config.settings.allowed_symbols_csv", "BTCUSDT", raising=False)
    ok, why = world.run()
    assert not ok and "허용되지 않습니다" in why and world.calls == []


@pytest.mark.parametrize("avail", ["479.78", "999.99"])
def test_main_never_orders_when_creation_was_short(world, avail):
    """그사이 잔액이 채워졌거나 주문 직전 조회가 실패해도 주 계정에 새 주문이 생기지 않는다 (Codex 검토)."""
    world.avail(avail)
    world.main_err = None                                                      # 주 계정 주문을 부르면 성공해 버리는 상황
    ok, why = world.run()
    assert ok and "서브만 진입" in why and world.calls == ["SUB0", "SUB1"] and world.rows()[0].status == "STOPPED"


def test_unknown_main_result_does_not_send_subs(world):
    world.avail("1015")
    world.main_err = TimeoutError("x")
    ok, _ = world.run()
    assert world.calls == ["MAIN"] and not ok
