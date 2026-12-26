"""👥 Fix 594 — 주 계정 증거금 부족 때 서브계정만 진입 (불변식 S1~S7 은 services/copy_solo.py)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import select

import app.core.crypto as crypto
from app.models.order import Order
from app.models.strategy_instance import StrategyInstance as SI
from app.models.strategy_stage_plan import StrategyStagePlan
from app.models.system_setting import SystemSetting
from app.services import copy_orders as CO
from app.services import copy_solo as S
from app.services.execution_service import PreflightCheckFailed

SHORT = "PreflightCheckFailed: 가용 USDT 마진 부족"
NOW = datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
def _fake_decrypt(monkeypatch):
    monkeypatch.setattr(crypto, "decrypt_text", lambda v: v.split(":", 1)[1] if isinstance(v, str) and ":" in v else v)


class Ex:
    """가짜 거래소·주문기 — 키마다 정한 대로."""

    def __init__(self, db, held=(), err=None, order_then_err=()):
        self.db, self.held, self.err, self.order_then_err, self.calls, self.closed = db, set(held), err or {}, set(order_then_err), [], []

    def __call__(self, keys):
        k, outer = keys["api_key"], self

        class Client:
            def get_position_risk(self, symbol):
                if k in outer.held:
                    return [{"symbol": symbol, "positionSide": "SHORT", "positionAmt": "-5"}]
                return []

            def cancel_all_orders(self, symbol):
                return None

        def start(sid, origin="auto", force_market=False):
            outer.calls.append((k, sid, origin, force_market))
            c = outer.db.get(SI, sid)
            if k in outer.order_then_err:
                outer.held.add(k)                                  # 체결됐는데 응답이 끊김
                raise TimeoutError("secret-url")
            if k in outer.err:
                raise outer.err[k]
            c.status, c.current_stage = "STAGE1_OPEN_PENDING", 1
            outer.db.commit()
        return SimpleNamespace(client=Client(), start_stage1=start,
                               emergency_close_position=lambda sid, quantity, purpose="auto": outer.closed.append(sid))


@pytest.fixture
def world(db_session, make_user, make_exchange_account, make_strategy):
    db = db_session
    u = make_user()
    main = make_exchange_account(user=u, api_key_enc="enc:MAIN", is_testnet=False)
    subs = [make_exchange_account(user=u, api_key_enc=f"enc:SUB{i}", is_testnet=False, copy_enabled=True, copy_capital_ratio=Decimal("0.5")) for i in range(2)]
    parent = make_strategy(user=u, exchange_account=main, symbol_str="CPYUSDT", side="SHORT", status="STOPPED",
                           total_capital=Decimal("1000"), entry_origin="auto_pumpflip")
    parent.entry_signal, parent.is_archived, parent.stopped_at = "pumpflip", True, NOW - timedelta(minutes=5)
    parent.entry_signal_meta = {"sig_t": 123, "sl": 1.5}
    parent.force_sl_enabled_override, parent.force_sl_roi_override = True, Decimal("50")
    db.add(StrategyStagePlan(strategy_instance_id=parent.id, stage_no=1, side="SHORT", trigger_mode="IMMEDIATE",
                             planned_capital=Decimal("1000"), planned_qty=Decimal("600")))
    db.add(SystemSetting(key=CO.MODE_KEY, value="on"))
    db.add(SystemSetting(key=S.S_MODE, value="1"))
    db.commit()
    db.refresh(parent)
    return SimpleNamespace(db=db, main=main, subs=subs, parent=parent, make=make_strategy, user=u)


def go(w, ex, **kw):
    a = {"fam_key": "pumpflip", "res": "stopped", "why": SHORT, "family_limit": 1500.0, "make_service": ex, **kw}
    return S.spawn_solo(w.db, w.parent, **a)


def kids(w):
    return w.db.execute(select(SI).where(SI.copy_parent_id == w.parent.id).order_by(SI.exchange_account_id)).scalars().all()


def test_both_subs_enter_with_own_keys_and_stops(world):
    ex = Ex(world.db)
    ok, text = go(world, ex)
    assert ok and text.startswith("주 계정 증거금 부족 — 서브만 진입")
    ks = kids(world)
    assert [k.total_capital for k in ks] == [Decimal("500.00")] * 2 and [k.stage_plans[0].planned_capital for k in ks] == [Decimal("500.00")] * 2
    assert all(S.is_solo(k) and k.entry_signal_meta["sig_t"] == 123 and k.force_sl_enabled_override and k.force_sl_roi_override == Decimal("50")
               and k.status == "STAGE1_OPEN_PENDING" and not k.is_archived for k in ks)
    assert [(c[0], c[2], c[3]) for c in ex.calls] == [("SUB0", "copy", True), ("SUB1", "copy", True)]
    assert not S.is_solo(world.parent)
    ok2, text2 = go(world, ex)                                     # 두 번 불러도 주문은 한 번
    assert not ok2 and "이미 있음" in text2 and len(ex.calls) == 2


@pytest.mark.parametrize("v", [None, "0", "on", "true", "", "1.0"])
def test_switch_off_is_noop(world, v):
    row = world.db.get(SystemSetting, S.S_MODE)
    if v is None:
        world.db.delete(row)
    else:
        row.value = v
    world.db.commit()
    ex = Ex(world.db)
    assert go(world, ex) == (False, "") and kids(world) == [] and ex.calls == []


@pytest.mark.parametrize("kw", [{"res": "unconfirmed"}, {"res": "started"}, {"why": "ValueError: Account kill-switch is enabled"}, {"why": "ValueError: 하루 최대"},
                                {"why": "BinanceAPIError: -2019"}, {"why": ""}, {"why": None}, {"fam_key": "pumpflipi4"}, {"fam_key": "pumpflip4hx"}])
def test_only_confirmed_margin_shortage_of_strategy_one(world, kw):
    ex = Ex(world.db)
    assert go(world, ex, **kw) == (False, "") and kids(world) == [] and ex.calls == []


def test_copy_switch_off_or_manual_parent(world):
    ex = Ex(world.db)
    world.db.get(SystemSetting, CO.MODE_KEY).value = "off"
    world.db.commit()
    assert go(world, ex)[0] is False
    world.db.get(SystemSetting, CO.MODE_KEY).value = "on"
    world.parent.entry_origin = "manual_modal"
    world.db.commit()
    assert go(world, ex)[0] is False and ex.calls == []


def test_existing_position_and_short_sub_skip_only_that_account(world):
    ex = Ex(world.db, held={"SUB0"})
    ok, text = go(world, ex)
    assert ok and [c[0] for c in ex.calls] == ["SUB1"] and "이미 있거나" in text


def test_sub_margin_short_stops_child_cleanly(world):
    ex = Ex(world.db, err={"SUB0": PreflightCheckFailed("부족"), "SUB1": PreflightCheckFailed("부족")})
    ok, text = go(world, ex)
    assert not ok and text.count("증거금 부족") == 2 and all(k.status == "STOPPED" and k.is_archived for k in kids(world))


def test_unknown_result_is_not_hidden(world):
    ex = Ex(world.db, order_then_err={"SUB0"})
    ok, text = go(world, ex)
    k = kids(world)[0]
    assert ok and "확인 필요" in text and "secret-url" not in text
    assert k.status == "WAITING" and not k.is_archived and k.last_error_code == "COPY_SOLO_START_UNCONFIRMED"


def _past(w, acc, pnl, *, days=1, status="STOPPED", signal="pumpflip"):
    x = w.make(user=w.user, exchange_account=acc, symbol_str="CPYUSDT", side="SHORT", status=status, total_capital=Decimal("500"))
    x.copy_parent_id, x.entry_signal, x.realized_pnl, x.stopped_at = 900000 + x.id, signal, Decimal(str(pnl)), None if status != "STOPPED" else NOW - timedelta(days=days)
    w.db.commit()


def test_loss_limit_per_sub(world):
    a, b = world.subs
    _past(world, a, -750)                                          # 1500 × 0.5 = 750 도달
    _past(world, b, -749)
    _past(world, b, -900, days=8)                                  # 7일 밖
    _past(world, b, -900, signal="other")                          # 다른 전략
    ex = Ex(world.db)
    ok, text = go(world, ex)
    assert ok and [c[0] for c in ex.calls] == ["SUB1"] and "한도 750 도달" in text


def test_loss_limit_counts_open_partial_and_override(world):
    _past(world, world.subs[0], -120, status="STAGE1_OPEN")
    world.db.add(SystemSetting(key=S.S_LIMIT, value="100"))
    world.db.commit()
    ex = Ex(world.db)
    go(world, ex)
    assert [c[0] for c in ex.calls] == ["SUB1"]


def test_bad_limit_blocks_everyone(world):
    ex = Ex(world.db)
    assert go(world, ex, family_limit=None)[0] is False and ex.calls == []


def test_one_broken_account_does_not_stop_the_other(world):
    base = Ex(world.db)

    def make(keys):
        if keys["api_key"] == "SUB0":
            raise RuntimeError("secret")
        return base(keys)
    ok, text = go(world, make)
    assert ok and [c[0] for c in base.calls] == ["SUB1"] and "secret" not in text


def test_mirror_close_keeps_solo_but_closes_normal_copy(world):
    ex = Ex(world.db)
    go(world, ex)
    a, b = kids(world)
    for k in (a, b):
        k.status = "STAGE1_OPEN"
    b.entry_signal_meta = {"sig_t": 123}                           # 보통 복제 자식
    world.db.commit()
    later = datetime.now(timezone.utc) + timedelta(hours=1)
    CO.mirror_close_once(world.db, now=later, make_service=ex)
    assert ex.closed == [b.id]


def test_same_signal_not_bought_again_and_symbol_held(world):
    from app.services import pump_flip_live as PL
    from app.workers.pump_flip_wait_worker import already_bought
    assert not already_bought(world.db, "CPYUSDT", 123)
    go(world, Ex(world.db))
    assert already_bought(world.db, "CPYUSDT", 123)
    for k in kids(world):
        k.status = "STAGE1_OPEN"
    world.db.commit()
    assert {x.symbol for x in PL._active(world.db)} == {"CPYUSDT"}


def test_open_live_wiring(world, monkeypatch):
    """open_live 전체 — 주 계정 증거금 부족이면 서브만, 스위치가 꺼져 있으면 지금처럼 거절."""
    from app.services import copy_solo, pump_flip_live as PL
    from tests.test_fix501_pump_flip_live import EV, OK, FakeDB, _svc
    monkeypatch.setattr(PL, "_mainnet_account_id", lambda db: 1)
    monkeypatch.setattr("app.services.auto_entry_start.start_or_stop", lambda *a, **k: ("stopped", SHORT))
    seen = {}

    def fake(db, si, **kw):
        seen.update(kw)
        return seen["ret"]
    monkeypatch.setattr(copy_solo, "spawn_solo", fake)
    run = lambda: PL.open_live(FakeDB(), "XUSDT", EV, OK, svc_factory=_svc([]), active_fn=lambda db: [], now=NOW, price_now=100.0)  # noqa: E731
    seen["ret"] = (True, "서브만")
    assert run() == (True, "서브만") and seen["fam_key"] == "pumpflip" and seen["family_limit"] == 150.0 and seen["res"] == "stopped"
    seen["ret"] = (False, "")
    ok, why = run()
    assert not ok and why == f"#42 1단계 시작 실패 → 주문 없이 멈춤: {SHORT}"


def test_order_rows_untouched(world):
    go(world, Ex(world.db))
    assert world.db.execute(select(Order).where(Order.strategy_instance_id == world.parent.id)).scalars().all() == []


def test_other_parent_same_signal_or_open_strategy_blocks(world):
    a, b = world.subs
    mk = lambda acc, st, meta: world.make(user=world.user, exchange_account=acc, symbol_str="CPYUSDT", side="SHORT", status=st)  # noqa: E731
    x = mk(a, "STOPPED", None)                                     # 같은 신호로 이미 샀다(다른 부모)
    x.entry_signal, x.entry_signal_meta, x.current_stage = "pumpflip", {"sig_t": 123}, 1
    mk(b, "WAITING", None)                                         # 사람이 만든 같은 종목 전략이 열려 있다
    world.db.commit()
    ex = Ex(world.db)
    ok, text = go(world, ex)
    assert not ok and ex.calls == [] and text.count("같은 종목 전략") == 2


@pytest.mark.parametrize("sig_t,stage", [(7, 1), (123, 0)])           # 옛 신호 · 같은 신호지만 주문 없이 멈춘 것
def test_old_signal_or_never_ordered_does_not_block(world, sig_t, stage):
    x = world.make(user=world.user, exchange_account=world.subs[0], symbol_str="CPYUSDT", side="SHORT", status="STOPPED")
    x.entry_signal, x.entry_signal_meta, x.current_stage = "pumpflip", {"sig_t": sig_t}, stage
    world.db.commit()
    ex = Ex(world.db)
    assert go(world, ex)[0] and len(ex.calls) == 2
