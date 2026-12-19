"""👥 다계정 3b — 복제 주문 · 주 계정 집계에서 자식 제외 · 부모 종료 따라 닫기.

불변식:
  C1 스위치 off(기본) = 자식 0 — 주 계정 동작 변화 없음
  C2 자식 수 ≤ 대상 계정 수, (부모, 계정) 자식은 하나뿐 — 두 번 불러도 늘지 않음
  C3 자식 자본 = 부모 자본 × 비율(소수 2자리 내림) ≤ 부모 자본 × 비율 상한
  C4 한 계정 실패가 부모·다른 계정을 막지 않음 (실패 = FAILED + COPY_ORDER_FAILED)
  C5 자식은 주 계정용 집계(동시 보유·하루 최대·손실 차단기)에 안 들어감
  C6 부모가 끝나고 여유 시간이 지난 열린 자식은 그 계정 키로 닫힘
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select

import app.core.crypto as crypto
from app.models.risk_event import RiskEvent
from app.models.strategy_instance import StrategyInstance
from app.models.strategy_stage_plan import StrategyStagePlan
from app.models.system_setting import SystemSetting
from app.services import copy_orders as CO


@pytest.fixture(autouse=True)
def _fake_decrypt(monkeypatch):
    monkeypatch.setattr(crypto, "decrypt_text", lambda v: v.split(":", 1)[1] if isinstance(v, str) and ":" in v else v)


class _Svc:
    """가짜 ExecutionService — 어느 키로 무엇을 불렀는지 기록."""
    calls: list = []
    fail_keys: set = set()

    def __init__(self, keys):
        self.keys = keys

        class _C:
            def cancel_all_orders(self, symbol):
                return None
        self.client = _C()

    def start_stage1(self, sid, origin, force_market=False):
        if self.keys["api_key"] in _Svc.fail_keys:
            raise RuntimeError("insufficient")
        _Svc.calls.append(("stage1", self.keys["api_key"], sid, origin))

    def emergency_close_position(self, sid, quantity, purpose="auto"):
        _Svc.calls.append(("close", self.keys["api_key"], sid, purpose))


@pytest.fixture(autouse=True)
def _reset_svc():
    _Svc.calls, _Svc.fail_keys = [], set()


def _setup(db, make_user, make_exchange_account, make_strategy, *, ratios=(Decimal("0.5"), Decimal("1.0")), mode="on"):
    u = make_user()
    main = make_exchange_account(user=u, api_key_enc="enc:MAIN", is_testnet=False)
    subs = [make_exchange_account(user=u, api_key_enc=f"enc:SUB{i}", is_testnet=False, copy_enabled=True,
                                  copy_capital_ratio=r) for i, r in enumerate(ratios)]
    parent = make_strategy(user=u, exchange_account=main, symbol_str="CPYUSDT", side="SHORT", status="STAGE1_OPEN",
                           total_capital=Decimal("100"), entry_origin="pumpflip")
    db.add(StrategyStagePlan(strategy_instance_id=parent.id, stage_no=1, side="SHORT", trigger_mode="IMMEDIATE",
                             planned_capital=Decimal("100"), planned_qty=Decimal("33.3"), additional_margin_usdt=Decimal("10")))
    if mode is not None:
        db.add(SystemSetting(key=CO.MODE_KEY, value=mode))
    db.commit()
    db.refresh(parent)
    return main, subs, parent


def _children(db, parent):
    return db.execute(select(StrategyInstance).where(StrategyInstance.copy_parent_id == parent.id)
                      .order_by(StrategyInstance.exchange_account_id)).scalars().all()


@pytest.mark.parametrize("mode", [None, "off", "OFF ", "maybe", ""])
def test_c1_off_means_no_children(db_session, make_user, make_exchange_account, make_strategy, mode):
    _m, _s, parent = _setup(db_session, make_user, make_exchange_account, make_strategy, mode=mode)
    assert CO.spawn_copies(db_session, parent, origin="auto", make_service=_Svc) == []
    assert _children(db_session, parent) == [] and _Svc.calls == []


def test_c2_c3_spawn_scaled_children_with_own_keys(db_session, make_user, make_exchange_account, make_strategy):
    main, subs, parent = _setup(db_session, make_user, make_exchange_account, make_strategy)
    res = CO.spawn_copies(db_session, parent, origin="auto", make_service=_Svc)
    assert [r["ok"] for r in res] == [True, True]
    kids = _children(db_session, parent)
    assert [k.exchange_account_id for k in kids] == [subs[0].id, subs[1].id]
    assert [k.total_capital for k in kids] == [Decimal("50.00"), Decimal("100.00")]
    assert all(k.symbol == "CPYUSDT" and k.side == "SHORT" and k.entry_origin == "pumpflip" for k in kids)
    plan0 = kids[0].stage_plans[0]
    assert plan0.planned_capital == Decimal("50.00") and plan0.planned_qty == Decimal("16.65") and plan0.additional_margin_usdt == Decimal("5.00")
    assert [(c[1], c[3]) for c in _Svc.calls] == [("SUB0", "copy"), ("SUB1", "copy")]   # 각자 계정 키 · origin copy
    # C2: 다시 불러도 자식이 늘지 않음
    again = CO.spawn_copies(db_session, parent, origin="auto", make_service=_Svc)
    assert [r["why"] for r in again] == ["already", "already"] and len(_children(db_session, parent)) == 2


def test_c4_one_account_failure_isolated(db_session, make_user, make_exchange_account, make_strategy):
    main, subs, parent = _setup(db_session, make_user, make_exchange_account, make_strategy)
    _Svc.fail_keys = {"SUB0"}
    res = CO.spawn_copies(db_session, parent, origin="auto", make_service=_Svc)
    assert [r["ok"] for r in res] == [False, True]
    kids = _children(db_session, parent)
    assert kids[0].status == "FAILED" and kids[1].status != "FAILED"
    ev = db_session.execute(select(RiskEvent).where(RiskEvent.event_type == "COPY_ORDER_FAILED")).scalars().all()
    assert len(ev) == 1 and "MAIN" not in (ev[0].message or "") and "SUB0" not in (ev[0].message or "")   # 키 미기록
    db_session.refresh(parent)
    assert parent.status == "STAGE1_OPEN"


def test_not_eligible_parents(db_session, make_user, make_exchange_account, make_strategy):
    main, subs, parent = _setup(db_session, make_user, make_exchange_account, make_strategy)
    assert CO.spawn_copies(db_session, parent, origin="manual", make_service=_Svc) == []      # 사람이 누름
    assert CO.spawn_copies(db_session, parent, origin="copy", make_service=_Svc) == []        # 자식의 진입
    parent.entry_origin = "manual_modal"                                                      # 사람이 만든 전략(모달)
    db_session.commit()
    assert CO.spawn_copies(db_session, parent, origin="auto", make_service=_Svc) == []
    sub_parent = make_strategy(exchange_account=subs[0], symbol_str="CPYUSDT", side="LONG")   # 주 계정 아님
    assert CO.spawn_copies(db_session, sub_parent, origin="auto", make_service=_Svc) == []
    assert _children(db_session, parent) == []


def test_ratio_above_max_and_ks_excluded(db_session, make_user, make_exchange_account, make_strategy):
    from app.models.account_kill_switch import AccountKillSwitch
    main, subs, parent = _setup(db_session, make_user, make_exchange_account, make_strategy,
                                ratios=(Decimal("1.5"), Decimal("0.3")))   # 1.5 > 상한 1.0
    db_session.add(AccountKillSwitch(exchange_account_id=subs[1].id, is_enabled=True))
    db_session.commit()
    assert CO.spawn_copies(db_session, parent, origin="auto", make_service=_Svc) == []


def test_c5_children_not_in_primary_counts(db_session, make_user, make_exchange_account, make_strategy):
    from app.services.position_limit import count_active_positions
    main, subs, parent = _setup(db_session, make_user, make_exchange_account, make_strategy)
    before = count_active_positions(db_session)
    CO.spawn_copies(db_session, parent, origin="auto", make_service=_Svc)
    for k in _children(db_session, parent):
        k.status = "STAGE1_OPEN"
    db_session.commit()
    assert count_active_positions(db_session) == before
    from app.services.family_loss_breaker import _closed_rows
    for k in _children(db_session, parent):
        k.status, k.stopped_at, k.realized_pnl = "STOPPED", datetime.now(timezone.utc), Decimal("-50")
    db_session.commit()
    ids = {r.sid for r in _closed_rows(db_session, datetime.now(timezone.utc) - timedelta(days=1))}
    assert not ids & {k.id for k in _children(db_session, parent)}


def test_c6_mirror_close_after_grace(db_session, make_user, make_exchange_account, make_strategy):
    main, subs, parent = _setup(db_session, make_user, make_exchange_account, make_strategy)
    CO.spawn_copies(db_session, parent, origin="auto", make_service=_Svc)
    for k in _children(db_session, parent):
        k.status = "STAGE1_OPEN"
    now = datetime.now(timezone.utc)
    parent.status, parent.stopped_at = "STOPPED", now - timedelta(seconds=CO.MIRROR_GRACE_SECONDS // 2)
    db_session.commit()
    _Svc.calls = []
    assert CO.mirror_close_once(db_session, now=now, make_service=_Svc)["closed"] == 0    # 여유 시간 안 = 자식 엔진에 맡김
    out = CO.mirror_close_once(db_session, now=now + timedelta(seconds=CO.MIRROR_GRACE_SECONDS), make_service=_Svc)
    assert out["closed"] == 2
    assert sorted(c[1] for c in _Svc.calls if c[0] == "close") == ["SUB0", "SUB1"]       # 각자 계정 키


def test_row_keys_for_child(db_session, make_user, make_exchange_account, make_strategy):
    main, subs, parent = _setup(db_session, make_user, make_exchange_account, make_strategy)
    CO.spawn_copies(db_session, parent, origin="auto", make_service=_Svc)
    k = _children(db_session, parent)[0]
    assert CO.row_keys(db_session, parent, {"api_key": "MAIN"}) == {"api_key": "MAIN"}
    assert CO.row_keys(db_session, k, {"api_key": "MAIN"})["api_key"] == "SUB0"


def test_execution_service_hook_and_gate_skip_wired():
    src = open("app/services/execution_service.py", encoding="utf-8").read()
    assert 'spawn_copies(self.db, strategy, origin=origin, force_market=(order.order_type == "MARKET"), manual_opt_in=copy_subs is True)' in src
    assert src.count("raise _CopySkipGate()") == 2 and "and not _is_copy_entry:" in src


def test_failed_not_overwritten_after_fill(db_session, make_user, make_exchange_account, make_strategy):
    main, subs, parent = _setup(db_session, make_user, make_exchange_account, make_strategy, ratios=(Decimal("0.5"),))

    class _FillThenFail(_Svc):
        def start_stage1(self, sid, origin, force_market=False):
            c = db_session.get(StrategyInstance, sid)
            c.status, c.current_stage, c.current_position_qty = "STAGE1_OPEN", 1, Decimal("5")
            db_session.commit()
            raise RuntimeError("tp placement failed")
    CO.spawn_copies(db_session, parent, origin="auto", make_service=_FillThenFail)
    k = _children(db_session, parent)[0]
    assert k.status == "STAGE1_OPEN"      # 체결된 자식은 FAILED 로 덮지 않는다
    assert db_session.execute(select(RiskEvent).where(RiskEvent.event_type == "COPY_ORDER_FAILED")).scalars().first() is not None


def test_copy_origin_string_alone_does_not_skip_gates():
    src = open("app/services/execution_service.py", encoding="utf-8").read()
    assert '_is_copy_entry = str(origin or "") == "copy" and getattr(strategy, "copy_parent_id", None) is not None' in src


def test_deleted_parent_child_stays_excluded_and_is_closed(db_session, make_user, make_exchange_account, make_strategy):
    from app.services.position_limit import count_active_positions
    main, subs, parent = _setup(db_session, make_user, make_exchange_account, make_strategy, ratios=(Decimal("0.5"),))
    CO.spawn_copies(db_session, parent, origin="auto", make_service=_Svc)
    k = _children(db_session, parent)[0]
    k.status = "STAGE1_OPEN"
    db_session.commit()
    before = count_active_positions(db_session)
    pid, kid = parent.id, k.id
    for sp in list(parent.stage_plans):
        db_session.delete(sp)
    db_session.delete(parent)
    db_session.commit()
    k = db_session.get(StrategyInstance, kid)
    assert k.copy_parent_id == pid                                  # 표시가 남는다(FK SET NULL 없음)
    assert count_active_positions(db_session) == before - 1         # 부모만 빠지고 자식은 여전히 제외
    _Svc.calls = []
    assert CO.mirror_close_once(db_session, make_service=_Svc)["closed"] == 1   # 부모 없음 = 따라 닫음


def test_stuck_child_alerted_once_and_untouched(db_session, make_user, make_exchange_account, make_strategy, monkeypatch):
    """Fix 538: 주문 전에 멈춘 복제(WAITING·단계 0·수량 없음)가 stuck_minutes 넘으면 알림 한 번 — 상태는 안 바꾼다."""
    from app.services import notification_service as NS
    sent = []
    status = {"v": "FAILED"}

    def _send(self, title, body):
        sent.append(title)
        return type("N", (), {"send_status": status["v"]})()
    monkeypatch.setattr(NS.NotificationService, "send_system_alert", _send)
    main, subs, parent = _setup(db_session, make_user, make_exchange_account, make_strategy, ratios=(Decimal("0.5"),))
    # 주문 전에 멈춘 자식 = 만들어진 WAITING 행 그대로
    k = CO.build_child(parent, account_id=subs[0].id, ratio=Decimal("0.5"), capital=Decimal("50"))
    db_session.add(k)
    db_session.commit()
    created = k.created_at if k.created_at.tzinfo else k.created_at.replace(tzinfo=timezone.utc)
    assert CO.stuck_children_once(db_session, now=created + timedelta(minutes=5))["stuck"] == 0      # 아직 10분 안 됨
    later = created + timedelta(minutes=CO.STUCK_MINUTES + 1)
    assert CO.stuck_children_once(db_session, now=later) == {"stuck": 1, "alerted": 0}               # 전송 실패 → 기록 안 함
    status["v"] = "SENT"
    assert CO.stuck_children_once(db_session, now=later) == {"stuck": 1, "alerted": 1}               # 다음 분 재시도
    assert CO.stuck_children_once(db_session, now=later) == {"stuck": 1, "alerted": 0}               # 보낸 뒤엔 한 번만
    db_session.refresh(k)
    assert k.status == "WAITING" and sent == [f"👥 서브계정 복제 대기 멈춤 #{k.id}"] * 2
    ev = db_session.execute(select(RiskEvent).where(RiskEvent.event_type == "COPY_CHILD_STUCK")).scalars().all()
    assert len(ev) == 1 and "enc:" not in ev[0].message


def test_stuck_minutes_setting(db_session):
    for v, exp in (("30", 30), ("1", CO.STUCK_MINUTES), ("abc", CO.STUCK_MINUTES), ("2000", CO.STUCK_MINUTES)):
        row = db_session.get(SystemSetting, CO.STUCK_KEY)
        if row is None:
            db_session.add(SystemSetting(key=CO.STUCK_KEY, value=v))
        else:
            row.value = v
        db_session.commit()
        assert CO.stuck_minutes(db_session) == exp


# ── Fix 540 (2026-12-12): 수량 단위 내림 · 시장가 따라가기 · 실패 알림 ──
@pytest.mark.parametrize("parent_qty,step,want", [
    ("13135", "1", "6567"), ("522093", "1", "261046"), ("18274", "1", "9137"), ("33.3", "0.1", "16.6"), ("33.3", None, "16.65")])
def test_fix540_child_qty_floored_to_step(db_session, make_user, make_exchange_account, make_strategy, parent_qty, step, want):
    from app.models.symbol import Symbol
    main, subs, parent = _setup(db_session, make_user, make_exchange_account, make_strategy, ratios=(Decimal("0.5"),))
    parent.stage_plans[0].planned_qty = Decimal(parent_qty)
    sym = db_session.execute(select(Symbol).where(Symbol.symbol == "CPYUSDT")).scalars().first()
    sym.step_size = Decimal(step) if step else None
    db_session.commit()
    CO.spawn_copies(db_session, parent, origin="auto", make_service=_Svc)
    assert _children(db_session, parent)[0].stage_plans[0].planned_qty == Decimal(want)


@pytest.mark.parametrize("fm", [True, False])
def test_fix540_market_follows_parent(db_session, make_user, make_exchange_account, make_strategy, fm):
    seen = []

    class _Rec(_Svc):
        def start_stage1(self, sid, origin, force_market=False):
            seen.append(force_market)
    main, subs, parent = _setup(db_session, make_user, make_exchange_account, make_strategy)
    CO.spawn_copies(db_session, parent, origin="auto", make_service=_Rec, force_market=fm)
    assert seen == [fm, fm]


def test_fix540_failure_alert_once_after_all_accounts(db_session, make_user, make_exchange_account, make_strategy, monkeypatch):
    from app.services.notification_service import NotificationService
    sent = []
    monkeypatch.setattr(NotificationService, "send_system_alert",
                        lambda self, *, title, body: sent.append((title, body, len(_Svc.calls))))
    main, subs, parent = _setup(db_session, make_user, make_exchange_account, make_strategy)
    _Svc.fail_keys = {"SUB0"}
    res = CO.spawn_copies(db_session, parent, origin="auto", make_service=_Svc)
    assert [r["ok"] for r in res] == [False, True]
    assert len(sent) == 1 and f"계정 #{subs[0].id}" in sent[0][1] and f"계정 #{subs[1].id}" not in sent[0][1]
    assert sent[0][2] == 1 and "SUB0" not in sent[0][1]   # 다른 계정 주문 뒤에 전송 · 키 미기록
    monkeypatch.setattr(NotificationService, "send_system_alert", lambda self, **k: (_ for _ in ()).throw(RuntimeError("x")))
    CO._alert_failures(db_session, parent, [(1, None, "e")])   # 전송 실패가 밖으로 안 나감


def test_fix540_alert_has_no_raw_error_and_covers_capital(db_session, make_user, make_exchange_account, make_strategy, monkeypatch):
    from app.services import copy_accounts
    from app.services.notification_service import NotificationService
    from app.integrations.binance.client import BinanceAPIError
    assert CO._safe_reason(RuntimeError("x code=123456")) == "RuntimeError"
    r = CO._safe_reason(BinanceAPIError("Binance API error: status=400, code=-1111, msg=x signature=SECRETXYZ", code=-1111))
    assert "-1111" in r and "SECRETXYZ" not in r and "msg" not in r
    sent = []
    monkeypatch.setattr(NotificationService, "send_system_alert", lambda self, *, title, body: sent.append(body))
    main, subs, parent = _setup(db_session, make_user, make_exchange_account, make_strategy)
    monkeypatch.setattr(copy_accounts, "copy_capital", lambda *_a, **_k: None)
    res = CO.spawn_copies(db_session, parent, origin="auto", make_service=_Svc)
    assert [x["why"] for x in res] == ["capital", "capital"] and len(sent) == 1 and "금액을 계산하지 못함" in sent[0]


def test_fix540_real_service_child_market_payload(db_session, make_user, make_exchange_account, make_strategy, monkeypatch):
    """진짜 ExecutionService 로 자식 1차 주문 본문을 본다 — 시장가 · 정수 수량(서버 12/12 ATUSDT 값)."""
    from app.models.symbol import Symbol
    from app.services.execution_service import ExecutionService
    main, subs, parent = _setup(db_session, make_user, make_exchange_account, make_strategy, ratios=(Decimal("0.5"),))
    parent.total_capital, parent.leverage = Decimal("1000"), 2
    p = parent.stage_plans[0]
    p.planned_capital, p.planned_qty, p.trigger_price = Decimal("1000"), Decimal("13135"), Decimal("0.15191")
    p.additional_margin_usdt = None
    db_session.execute(select(Symbol).where(Symbol.symbol == "CPYUSDT")).scalars().first().step_size = Decimal("1")
    db_session.commit()
    sent = []

    class _Ad:
        def place_order(self, payload):
            sent.append(payload)
            return {"orderId": len(sent), "status": "NEW"}
    monkeypatch.setattr(ExecutionService, "_assert_symbol_allowed", lambda self, s: None)
    monkeypatch.setattr(ExecutionService, "ensure_isolated_margin", lambda self, s: None)
    monkeypatch.setattr(ExecutionService, "apply_leverage", lambda self, s: None)
    monkeypatch.setattr(ExecutionService, "_preflight_entry_market_check", lambda self, *a, **k: None)
    monkeypatch.setattr(ExecutionService, "_fetch_current_mark_price", lambda self, s: Decimal("0.15226"))

    def _mk(keys):
        svc = ExecutionService(db_session, **keys)
        svc.execution_router = type("R", (), {"route_for_type": lambda self, t: _Ad()})()
        return svc
    for fm in (True, False):
        for c in _children(db_session, parent):
            c.copy_parent_id = None
        db_session.commit()
        res = CO.spawn_copies(db_session, parent, origin="auto", make_service=_mk, force_market=fm)
        assert res and res[0]["ok"], res
    assert [s["type"] for s in sent] == ["MARKET", "LIMIT"]
    assert Decimal(sent[0]["quantity"]) == Decimal("6567") and Decimal(sent[1]["quantity"]) == Decimal("6567")
