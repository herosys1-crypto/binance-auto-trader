"""👥 Fix 542 — 서브계정 복제 대조·아침 점검. 불변식 V1~V4 는 app/services/copy_verify.py 머리말."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from hypothesis import given, strategies as st
from sqlalchemy import select

import app.core.crypto as crypto
from app.integrations.binance.client import BinanceAPIError, BinanceClient
from app.models.order import Order
from app.models.risk_event import RiskEvent
from app.models.strategy_stage_plan import StrategyStagePlan
from app.models.symbol import Symbol
from app.models.system_setting import SystemSetting
from app.services import copy_orders as CO
from app.services import copy_verify as CV

NOW = datetime.now(timezone.utc)


def _pos(amt="-6672", price="0.1498", sym="CPYUSDT", side="SHORT"):
    return {"symbol": sym, "positionSide": side, "positionAmt": amt, "entryPrice": price, "markPrice": "0.15"}


class World:
    def __init__(self):
        self.pos, self.balance, self.test_error, self.tests, self.msgs, self.send_ok = {}, "9000", None, [], [], True

    def client(self, keys):
        w, key = self, keys["api_key"]

        class C:   # 주문·취소 함수가 없다 — 부르면 AttributeError (V1)
            def get_position_risk(self, symbol=None):
                r = w.pos.get(key, [_pos(amt="0")])
                if isinstance(r, Exception):
                    raise r
                return r

            def get_balance(self):
                return [{"asset": "USDT", "availableBalance": w.balance}]

            def test_order(self, payload):
                w.tests.append((key, payload))
                if w.test_error:
                    raise w.test_error
                return {}
        return C()


@pytest.fixture
def w(db_session, make_user, make_exchange_account, make_strategy, monkeypatch):
    monkeypatch.setattr(crypto, "decrypt_text", lambda v: v.split(":", 1)[1] if isinstance(v, str) and ":" in v else v)
    db, u, w = db_session, make_user(), World()
    w.db = db
    w.main = make_exchange_account(user=u, api_key_enc="enc:MAIN", is_testnet=False)
    w.subs = [make_exchange_account(user=u, api_key_enc=f"enc:SUB{i}", is_testnet=False, copy_enabled=True,
                                    copy_capital_ratio=Decimal("0.5")) for i in (0, 1)]
    w.parent = p = make_strategy(user=u, exchange_account=w.main, symbol_str="CPYUSDT", side="SHORT", status="STAGE1_OPEN",
                                 total_capital=Decimal("1000"), entry_origin="auto_pumpflip")
    p.leverage, p.current_stage = 2, 1
    db.add(StrategyStagePlan(strategy_instance_id=p.id, stage_no=1, side="SHORT", trigger_mode="IMMEDIATE",
                             planned_capital=Decimal("1000"), planned_qty=Decimal("13135")))
    db.add(SystemSetting(key=CO.MODE_KEY, value="on"))
    s = db.execute(select(Symbol).where(Symbol.symbol == "CPYUSDT")).scalars().first()
    s.step_size, s.status = Decimal("1"), "TRADING"
    db.commit()
    db.refresh(p)
    w.entry = _order(db, p, "13135", "0.1524")
    w.kids = []
    for i, a in enumerate(w.subs):
        c = CO.build_child(p, account_id=a.id, ratio=Decimal("0.5"), capital=Decimal("500"), step_size=1)
        c.status, c.current_stage = "STAGE1_OPEN", 1
        db.add(c)
        db.commit()
        _order(db, c, "6672", "0.1498")
        w.kids.append(c)
        w.pos[f"SUB{i}"] = [_pos()]

    def send(_db, title, body):
        w.msgs.append((title, body))
        return w.send_ok
    monkeypatch.setattr(CV, "_send", send)
    w.run = lambda now=None: CV.verify_entries_once(db, now=now or NOW, make_client=w.client)
    w.events = lambda: db.execute(select(RiskEvent).where(RiskEvent.event_type == CV.EVENT)).scalars().all()
    return w


def _order(db, si, qty, price, *, purpose="ENTRY", status="FILLED", age=5, executed=None):
    o = Order(strategy_instance_id=si.id, stage_no=1, purpose=purpose, symbol=si.symbol, side="SELL", position_side="SHORT",
              order_type="MARKET", client_order_id=f"t{si.id}-{purpose}-{status}", orig_qty=Decimal(qty),
              executed_qty=Decimal(qty if executed is None else executed), avg_price=Decimal(price), status=status,
              created_at=NOW - timedelta(minutes=age), updated_at=NOW - timedelta(minutes=age))
    db.add(o)
    db.commit()
    return o


def _del_child(w, i):
    w.db.query(Order).filter(Order.strategy_instance_id == w.kids[i].id).delete()
    w.db.delete(w.kids[i])
    w.db.commit()


def test_all_good_is_told_once(w):
    assert w.run() == {"checked": 1, "bad": 0, "sent": 1}
    title, body = w.msgs[0]
    assert "정상" in title and f"#{w.parent.id}" in title and body.count("✅") == 2 and "6,672개" in body
    assert w.run()["checked"] == 0 and len(w.msgs) == 1 and len(w.events()) == 1


def test_missing_position_is_bad(w):
    w.pos["SUB1"] = [_pos(amt="0")]
    w.db.query(Order).filter(Order.strategy_instance_id == w.kids[1].id).delete()
    w.kids[1].status, w.kids[1].current_stage = "FAILED", 0
    w.db.commit()
    assert w.run()["bad"] == 1
    assert "확인 필요" in w.msgs[0][0] and "포지션 없음 (상태 FAILED)" in w.msgs[0][1] and "다시 따라 넣기" in w.msgs[0][1]
    assert w.events()[0].severity == "WARN"


def test_failed_row_with_real_position_is_bad(w):
    w.kids[0].status = "FAILED"
    w.db.commit()
    assert w.run()["bad"] == 1 and "손절·익절이 안 걸릴 수" in w.msgs[0][1]


def test_wrong_size_is_bad(w):
    w.pos["SUB0"] = [_pos(amt="-3000")]
    assert w.run()["bad"] == 1 and "금액 다름" in w.msgs[0][1]


@pytest.mark.parametrize("field,value,why", [("is_active", False, "꺼져"), ("hedge_mode_enabled", False, "Hedge"),
                                             ("copy_capital_ratio", Decimal("3"), "비율")])
def test_excluded_account_is_not_silent(w, field, value, why):
    _del_child(w, 1)
    setattr(w.subs[1], field, value)
    w.db.commit()
    assert w.run()["bad"] == 1 and "따라 하지 않음" in w.msgs[0][1] and why in w.msgs[0][1]


def test_kill_switch_is_not_silent(w, monkeypatch):
    from app.services.account_kill_switch_service import AccountKillSwitchService as K
    _del_child(w, 1)
    monkeypatch.setattr(K, "is_enabled", lambda self, aid: aid == w.subs[1].id)
    assert w.run()["bad"] == 1 and "Kill-Switch" in w.msgs[0][1]


def test_no_child_row_is_bad(w):
    _del_child(w, 0)
    assert w.run()["bad"] == 1 and "기록이 없음" in w.msgs[0][1]


def test_query_failure_waits_then_says_unknown(w):
    w.pos["SUB0"] = BinanceAPIError("x signature=SECRET", status_code=401, code=-2015)
    assert w.run()["checked"] == 0 and w.msgs == []
    assert w.run(NOW + timedelta(minutes=11))["bad"] == 1
    assert "확인 못 함" in w.msgs[0][1] and "-2015" in w.msgs[0][1] and "SECRET" not in w.msgs[0][1]


def test_already_closed_child_is_fine(w):
    w.pos["SUB0"] = [_pos(amt="0")]
    w.kids[0].status = "STOPPED"
    _order(w.db, w.kids[0], "6672", "0.13", purpose="EXIT")
    assert w.run()["bad"] == 0 and "이미 정리됨" in w.msgs[0][1]


def test_vanished_position_without_exit_is_not_ok(w):
    w.pos["SUB0"] = [_pos(amt="0")]
    _order(w.db, w.kids[0], "100", "0.13", purpose="EXIT")        # 일부만 나간 기록으로는 설명이 안 된다
    assert w.run()["checked"] == 0                                # 먼저 기다려 보고
    assert w.run(NOW + timedelta(minutes=11))["bad"] == 1 and "청산 기록이 없음" in w.msgs[0][1]


def test_partial_exit_counts_filled_exits_only(w):
    w.pos["SUB0"] = [_pos(amt="-3000")]
    o = _order(w.db, w.kids[0], "3672", "0.13", purpose="EXIT", status="NEW", executed="0")
    assert w.run()["bad"] == 1                                    # 미체결 청산 주문은 핑계가 안 된다
    w.db.query(RiskEvent).delete()
    o.executed_qty = Decimal("3672")
    w.db.commit()
    assert w.run()["bad"] == 0 and "일부 청산" in w.msgs[-1][1]


def test_one_account_error_does_not_hide_others(w, monkeypatch):
    real = CV._verify_one

    def boom(db, parent, a, *r):
        if a.id == w.subs[0].id:
            raise RuntimeError("x")
        return real(db, parent, a, *r)
    monkeypatch.setattr(CV, "_verify_one", boom)
    w.pos["SUB1"] = [_pos(amt="-10")]
    assert w.run(NOW + timedelta(minutes=11))["bad"] == 2
    assert "확인 중 오류" in w.msgs[0][1] and "금액 다름" in w.msgs[0][1]


def test_late_filled_limit_entry_is_checked(w):
    w.entry.created_at = NOW - timedelta(hours=30)                # 오래전에 낸 지정가가 5분 전에 체결
    w.entry.updated_at = NOW - timedelta(minutes=5)
    w.db.commit()
    assert w.run()["checked"] == 1


def test_send_failure_retries_next_minute(w):
    w.send_ok = False
    w.run()
    assert w.events() == []
    w.send_ok = True
    assert w.run()["sent"] == 1 and len(w.events()) == 1


@pytest.mark.parametrize("age", [1, 180])
def test_too_new_or_too_old_is_skipped(w, age):
    w.entry.updated_at = NOW - timedelta(minutes=age)
    w.db.commit()
    assert w.run()["checked"] == 0


@pytest.mark.parametrize("key,value,msgs,events", [(CV.MODE_KEY, "off", 0, 0), (CV.MODE_KEY, "fail", 0, 1)])
def test_verify_mode(w, key, value, msgs, events):
    w.db.add(SystemSetting(key=key, value=value))
    w.db.commit()
    w.run()
    assert (len(w.msgs), len(w.events())) == (msgs, events)


def test_copy_off_or_manual_parent_is_skipped(w):
    w.parent.entry_origin = "manual_modal"
    w.db.commit()
    assert w.run()["checked"] == 0
    w.parent.entry_origin = "auto_pumpflip"
    w.db.get(SystemSetting, CO.MODE_KEY).value = "off"
    w.db.commit()
    assert w.run()["checked"] == 0


# ── B. 아침 점검 ─────────────────────────────────────────────
def test_daily_ok_is_silent_and_uses_test_order_only(w):
    r = CV.daily_check(w.db, make_client=w.client)
    assert r == {"accounts": 2, "problems": 0, "sent": False} and w.msgs == []
    assert [k for k, _ in w.tests] == ["SUB0", "SUB1"]
    p = dict(w.tests[0][1])
    assert Decimal(p.pop("quantity")) == 6666 and p == {"symbol": "CPYUSDT", "side": "SELL", "positionSide": "SHORT", "type": "MARKET"}


def test_daily_reports_reject_and_low_balance(w):
    w.test_error, w.balance = BinanceAPIError("raw SECRET", status_code=400, code=-1111), "100"
    r = CV.daily_check(w.db, make_client=w.client)
    body = w.msgs[0][1]
    assert r["problems"] == 4 and "-1111" in body and "잔액 부족" in body and "SECRET" not in body


def test_daily_reports_excluded_and_query_error(w):
    w.subs[0].is_active = False
    w.pos["SUB1"] = BinanceAPIError("x", status_code=401, code=-2015)
    w.db.commit()
    CV.daily_check(w.db, make_client=w.client)
    assert "계정이 꺼져" in w.msgs[0][1] and "API 키·IP" in w.msgs[0][1] and w.tests == []


def test_daily_send_failure_is_visible(w):
    w.balance, w.send_ok = "0", False
    with pytest.raises(RuntimeError):
        CV.daily_check(w.db, make_client=w.client)


def test_daily_off_does_nothing(w):
    w.db.get(SystemSetting, CO.MODE_KEY).value = "off"
    w.db.commit()
    assert CV.daily_check(w.db, make_client=w.client)["accounts"] == 0 and w.tests == []


def test_client_test_order_never_hits_real_path(monkeypatch):
    calls = []
    c = BinanceClient(api_key="k", api_secret="s", is_testnet=False)
    monkeypatch.setattr(c, "_request", lambda m, p, **k: calls.append((m, p, k["signed"])) or {})
    c.test_order({"symbol": "A"})
    assert calls == [("POST", "/fapi/v1/order/test", True)]


# ── 속성: 포지션 0 인데 진입 기록도 없으면 절대 정상이 아니다 · 금액이 허용폭 밖이면 절대 정상이 아니다 ──
num = st.decimals(min_value=Decimal("0"), max_value=Decimal("100000"), places=3, allow_nan=False, allow_infinity=False)


@given(num, st.decimals(min_value=Decimal("0.001"), max_value=Decimal("1000"), places=3), num, st.integers(1, 20),
       st.sampled_from(["STAGE1_OPEN", "WAITING", "FAILED", "STOPPED"]), st.booleans())
def test_judge_never_calls_bad_state_ok(qty, price, cap, lev, status, filled):
    child = SimpleNamespace(status=status, current_stage=1, leverage=lev, stage_plans=[SimpleNamespace(stage_no=1, planned_capital=cap)])
    orders = [SimpleNamespace(purpose="ENTRY", executed_qty=Decimal("1"), status="FILLED", stage_no=1)] if filled else []
    kind, _ = CV.judge_child(child, orders, {"positionAmt": -qty, "entryPrice": price})
    if qty == 0:
        assert kind == (CV.WAIT if filled else CV.BAD)
    elif kind == CV.OK:
        assert status not in ("FAILED", "STOPPED") and abs(qty * price - cap * lev) <= cap * lev * CV.SIZE_TOL and cap > 0


def test_fix572_manual_parent_with_children_is_verified(w):
    """사람이 체크해 복제한 기존 방식 전략도 대조하고, 복제 행이 없는 수동 전략은 조용하다."""
    w.parent.entry_origin, w.parent.entry_profile = "manual_modal", "legacy_manual"
    w.db.commit()
    w.pos["SUB1"] = [_pos(amt="-3000")]
    r = w.run()
    assert r["checked"] == 1 and r["bad"] == 1 and len(w.msgs) == 1


def test_fix572_manual_parent_without_children_is_silent(w):
    w.parent.entry_origin, w.parent.entry_profile = "manual_modal", "legacy_manual"
    for i in (0, 1):
        _del_child(w, i)
    w.db.commit()
    assert w.run()["checked"] == 0 and w.msgs == []
