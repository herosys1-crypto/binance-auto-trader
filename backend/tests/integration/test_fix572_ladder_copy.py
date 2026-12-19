"""👥 Fix 572 — 기존 방식 전략을 시작하면서 「서브계정에도 같이 넣기」를 체크했을 때만 복제.

불변식: ①체크가 없으면 예전과 같다 ②기존 방식이 아니면 체크해도 복제 안 함 ③계정마다 자식 최대 1개
        ④복제할 수 없으면 주 계정 주문도 없다 ⑤성공+실패 = 대상 수 · 복제 실패가 주 계정을 실패시키지 않는다.
"""
from decimal import Decimal
from itertools import product

import pytest
from fastapi import HTTPException
from sqlalchemy import select

import app.core.crypto as crypto
from app.api.v1.strategies import control
from app.models.strategy_instance import StrategyInstance
from app.models.strategy_stage_plan import StrategyStagePlan
from app.models.system_setting import SystemSetting
from app.services import copy_orders as CO
from app.services import copy_retry, copy_verify


class _Svc:
    calls: list = []
    fail: set = set()

    def __init__(self, keys):
        self.keys = keys
        self.client = type("C", (), {"cancel_all_orders": lambda s, symbol: None})()

    def start_stage1(self, sid, origin, force_market=False):
        if self.keys["api_key"] in _Svc.fail:
            raise RuntimeError("insufficient")
        _Svc.calls.append((self.keys["api_key"], sid, origin))


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.setattr(crypto, "decrypt_text", lambda v: v.split(":", 1)[1] if isinstance(v, str) and ":" in v else v)
    _Svc.calls, _Svc.fail = [], set()


def _setup(db, make_user, make_exchange_account, make_strategy, *, mode="on", n=2, profile="legacy_manual", origin="manual_modal"):
    u = make_user()
    main = make_exchange_account(user=u, api_key_enc="enc:MAIN", is_testnet=False)
    subs = [make_exchange_account(user=u, api_key_enc=f"enc:SUB{i}", is_testnet=False, copy_enabled=True, copy_capital_ratio=Decimal("0.5"))
            for i in range(n)]
    p = make_strategy(user=u, exchange_account=main, symbol_str="LADUSDT", side="SHORT", status="WAITING",
                      total_capital=Decimal("4000"), entry_origin=origin, entry_profile=profile)
    for no, (cap, trg) in enumerate([("1000", None), ("1000", "30"), ("2000", "30")], 1):   # 사장님 사다리
        db.add(StrategyStagePlan(strategy_instance_id=p.id, stage_no=no, side="SHORT", trigger_mode="IMMEDIATE" if no == 1 else "PRICE_UP_PCT",
                                 trigger_percent=Decimal(trg) if trg else None, planned_capital=Decimal(cap), planned_qty=Decimal(cap)))
    if mode is not None:
        db.add(SystemSetting(key=CO.MODE_KEY, value=mode))
    db.commit()
    db.refresh(p)
    return main, subs, p


def _kids(db, p):
    return db.execute(select(StrategyInstance).where(StrategyInstance.copy_parent_id == p.id).order_by(StrategyInstance.exchange_account_id)).scalars().all()


def test_only_exact_opt_in_on_legacy_manual(db_session, make_user, make_exchange_account, make_strategy):
    _m, _s, p = _setup(db_session, make_user, make_exchange_account, make_strategy)
    origins, profiles = ("manual_modal", "pumpflip", None), ("legacy_manual", "obv_auto", None)
    for eo, ep, act, opt in product(origins, profiles, ("manual", "auto", "copy"), (True, False, 1, "true", None)):
        p.entry_origin, p.entry_profile = eo, ep
        old = act == "auto" and eo != "manual_modal"                       # 지금까지의 자동 복제
        new = opt is True and act == "manual" and eo == "manual_modal" and ep == "legacy_manual"
        assert CO.eligible_parent(db_session, p, act, manual_opt_in=opt) is (old or new), (eo, ep, act, opt)
        assert CO.eligible_parent(db_session, p, act) is old
    db_session.rollback()


def test_spawn_whole_ladder_once_per_account(db_session, make_user, make_exchange_account, make_strategy):
    _m, subs, p = _setup(db_session, make_user, make_exchange_account, make_strategy)
    assert CO.spawn_copies(db_session, p, origin="manual", make_service=_Svc) == [] and _kids(db_session, p) == []
    r = CO.spawn_copies(db_session, p, origin="manual", make_service=_Svc, manual_opt_in=True)
    assert [x["ok"] for x in r] == [True, True]
    for k in _kids(db_session, p):
        plans = sorted(k.stage_plans, key=lambda x: x.stage_no)
        assert [x.planned_capital for x in plans] == [Decimal("500"), Decimal("500"), Decimal("1000")]
        assert [x.trigger_percent for x in plans][1:] == [Decimal("30"), Decimal("30")]
    CO.spawn_copies(db_session, p, origin="manual", make_service=_Svc, manual_opt_in=True)
    assert len(_kids(db_session, p)) == 2 and len(_Svc.calls) == 2          # 두 번 눌러도 계정마다 하나


def test_one_account_fails_other_goes(db_session, make_user, make_exchange_account, make_strategy):
    _m, subs, p = _setup(db_session, make_user, make_exchange_account, make_strategy)
    _Svc.fail = {"SUB0"}
    r = CO.spawn_copies(db_session, p, origin="manual", make_service=_Svc, manual_opt_in=True)
    assert len(r) == 2 and sum(x["ok"] for x in r) == 1
    t = CO.result_text(r)
    assert f"1곳 주문함 (#{subs[1].id})" in t and f"1곳 실패 (#{subs[0].id})" in t and "insufficient" not in t
    db_session.refresh(p)
    assert p.status == "WAITING"                                            # 주 계정 전략은 건드리지 않는다
    bad = _kids(db_session, p)[0]
    assert bad.status == "FAILED"
    p.status, p.current_stage, p.current_position_qty = "STAGE1_OPEN", 1, Decimal("5")     # 주 계정이 들어간 그대로면 「다시 따라 넣기」가 된다
    db_session.commit()
    assert copy_retry._check_parent(db_session, bad, p.user_id).id == p.id
    p.entry_profile = "obv_auto"
    db_session.commit()
    with pytest.raises(copy_retry.CopyRetryRefused):
        copy_retry._check_parent(db_session, bad, p.user_id)


def test_verify_follows_only_manual_parents_with_children(db_session, make_user, make_exchange_account, make_strategy):
    _m, _s, p = _setup(db_session, make_user, make_exchange_account, make_strategy)
    assert CO.followed_parent(db_session, p) is False                       # 체크 안 한 수동 전략은 알림 없음
    CO.spawn_copies(db_session, p, origin="manual", make_service=_Svc, manual_opt_in=True)
    assert CO.followed_parent(db_session, p) is True
    assert "followed_parent" in open(copy_verify.__file__, encoding="utf-8").read()


class _Exec:
    """가짜 주 계정 주문기."""
    started: list = []

    def __init__(self, db, **_k):
        self.last_copies = []

    def start_stage1(self, sid, *, origin, **kw):
        _Exec.started.append((sid, origin, kw))
        if kw.get("copy_subs"):
            self.last_copies = [{"account_id": 5, "ok": True}, {"account_id": 7, "ok": False}]


@pytest.fixture
def fake_exec(monkeypatch):
    _Exec.started = []
    monkeypatch.setattr(control, "ExecutionService", _Exec)
    monkeypatch.setattr(control, "decrypt_text", lambda x: x, raising=False)
    return _Exec


def test_start_without_body_is_unchanged(db_session, make_user, make_exchange_account, make_strategy, fake_exec):
    _m, _s, p = _setup(db_session, make_user, make_exchange_account, make_strategy)
    r = control.start_strategy(p.id, None, db_session, p.user_id)
    assert fake_exec.started == [(p.id, "manual", {})] and r.message == "Stage 1 order submitted"


def test_start_with_copy_reports_each_account(db_session, make_user, make_exchange_account, make_strategy, fake_exec):
    _m, _s, p = _setup(db_session, make_user, make_exchange_account, make_strategy)
    r = control.start_strategy(p.id, control.StartRequest(copy_subs=True), db_session, p.user_id)
    assert fake_exec.started == [(p.id, "manual", {"copy_subs": True})]
    assert "1곳 주문함 (#5)" in r.message and "1곳 실패 (#7)" in r.message


@pytest.mark.parametrize("kw", [{"mode": "off"}, {"n": 0}, {"profile": "obv_auto"}])
def test_cannot_copy_means_no_parent_order(db_session, make_user, make_exchange_account, make_strategy, fake_exec, kw):
    _m, _s, p = _setup(db_session, make_user, make_exchange_account, make_strategy, **kw)
    with pytest.raises(HTTPException) as e:
        control.start_strategy(p.id, control.StartRequest(copy_subs=True), db_session, p.user_id)
    assert e.value.status_code == 400 and "시작하지 않았습니다" in str(e.value.detail) and fake_exec.started == []
    db_session.refresh(p)
    assert p.status == ("WAITING" if kw.get("profile") else "STOPPED")       # 다른 가족의 예약 대기는 건드리지 않는다


def test_block_never_touches_open_position(db_session, make_user, make_exchange_account, make_strategy, fake_exec):
    _m, subs, p = _setup(db_session, make_user, make_exchange_account, make_strategy, mode="off")
    p.status, p.current_stage = "STAGE1_OPEN", 1
    db_session.commit()
    with pytest.raises(HTTPException):
        control.start_strategy(p.id, control.StartRequest(copy_subs=True), db_session, p.user_id)
    db_session.refresh(p)
    assert p.status == "STAGE1_OPEN" and fake_exec.started == []


def test_sub_account_strategy_is_blocked(db_session, make_user, make_exchange_account, make_strategy, fake_exec):
    _m, subs, p = _setup(db_session, make_user, make_exchange_account, make_strategy)
    p.exchange_account_id = subs[0].id
    db_session.commit()
    assert "주 계정 전략만" in CO.manual_copy_block(db_session, p)


def test_route_is_not_swallowed_by_strategy_id():
    """경로 /strategies/copy/targets 가 실제로 자기 함수에 닿는다."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.api.deps import get_current_user_id, get_db
    from app.api.v1 import strategies as S
    app = FastAPI()
    app.include_router(S.router)
    app.dependency_overrides[get_db] = lambda: object()
    app.dependency_overrides[get_current_user_id] = lambda: 1
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(CO, "mode_on", lambda db: False)
        paths = [r.path for r in app.routes if r.path.endswith("/copy/targets")]
        r = TestClient(app).get(paths[0])
    assert len(paths) == 1 and r.status_code == 200 and r.json() == {"enabled": False, "targets": []}


@pytest.mark.parametrize("v", ["true", 1, "yes", None])
def test_body_is_strict(v):
    with pytest.raises(ValueError):
        control.StartRequest(copy_subs=v)


def test_targets_endpoint_shows_no_secrets(db_session, make_user, make_exchange_account, make_strategy):
    from app.api.v1.strategies.copy_retry import copy_targets_now
    _m, subs, p = _setup(db_session, make_user, make_exchange_account, make_strategy)
    r = copy_targets_now(db_session, p.user_id)
    assert r["enabled"] is True and [set(t) for t in r["targets"]] == [{"account_id", "ratio"}] * 2
    db_session.get(SystemSetting, CO.MODE_KEY).value = "off"
    db_session.commit()
    assert copy_targets_now(db_session, p.user_id) == {"enabled": False, "targets": []}


def test_ladder_preset_numbers_are_the_owners():
    js = open("app/static/js/cm-ladder.js", encoding="utf-8").read()
    assert "capitals: [1000, 1000, 2000], triggers: [null, 30, 30], leverage: 1" in js


def test_start_over_http(db_session, make_user, make_exchange_account, make_strategy, fake_exec, monkeypatch):
    """실제 HTTP 본문: 없음 = 예전 그대로 · true = 복제 · 문자열 "true" = 422(주문 없음)."""
    from fastapi import FastAPI
    import asyncio
    import fastapi.routing
    import httpx
    from app.api.deps import get_current_user_id, get_db
    from app.api.v1 import strategies as S
    _m, _s, p = _setup(db_session, make_user, make_exchange_account, make_strategy)
    app = FastAPI()
    app.include_router(S.router)
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_current_user_id] = lambda: p.user_id

    async def same_thread(fn, *a, **k):                                      # 메모리 DB 는 스레드를 건너지 못한다
        return fn(*a, **k)
    monkeypatch.setattr(fastapi.routing, "run_in_threadpool", same_thread)

    def post(u, **kw):
        async def go():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
                return await c.post(u, **kw)
        return asyncio.run(go())
    url = next(r.path for r in app.routes if r.path.endswith("/{strategy_id}/start")).replace("{strategy_id}", str(p.id))
    assert post(url, json={"copy_subs": "true"}).status_code == 422 and fake_exec.started == []
    assert post(url).status_code == 200 and fake_exec.started[-1][2] == {}
    assert "서브계정:" in post(url, json={"copy_subs": True}).json()["message"] and fake_exec.started[-1][2] == {"copy_subs": True}


def test_modal_state_is_rebuilt_each_open():
    """사다리 표시(_ladder572)는 창을 열 때 cmState 를 새로 만들어 사라진다 — 다음 창을 덮어쓰지 않는다."""
    js = open("app/static/js/cm-open-modal.js", encoding="utf-8").read()
    body = js[js.index("async function openCreateModal("):]
    assert body.index("cmState = { accountId: null") < body.index("finishLadderOpen()")
