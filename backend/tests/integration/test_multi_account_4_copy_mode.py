"""👥 다계정 4단계 (Fix 536) — 복제 전역 스위치 API + 서브계정 상태 · 경고.

  M1 켜기·끄기 = system_settings copy_orders_mode 한 줄 + RiskEvent COPY_MODE_CHANGED (주문 없음)
  M2 상태 = 복제 켠 실 서브계정만(주 계정·테스트넷·복제 끔 제외) · 열린 복제 수는 계정별
  M3 경고: 복제 계정 없음 · 손실 한도 없음 · KS 켜짐 · 스트림 끊김 · 계정 꺼짐 · 단방향
"""
from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from app.api.v1 import exchange_accounts as E
from app.models.risk_event import RiskEvent
from app.models.system_setting import SystemSetting
from app.services import copy_orders as CO


def _accounts(db, make_user, make_exchange_account):
    u = make_user()
    main = make_exchange_account(user=u, is_testnet=False)
    sub = make_exchange_account(user=u, is_testnet=False, copy_enabled=True, copy_capital_ratio=Decimal("0.5"),
                                label="서브A", daily_loss_limit_usdt=Decimal("50"))
    make_exchange_account(user=u, is_testnet=False)                                  # 복제 끔
    make_exchange_account(user=u, is_testnet=True, copy_enabled=True)                # 테스트넷
    return u, main, sub


def test_m1_toggle_writes_setting_and_event(db_session, make_user, make_exchange_account):
    u, main, sub = _accounts(db_session, make_user, make_exchange_account)
    assert E.copy_mode_status(db_session)["mode"] == "off"                          # 설정 없음 = off
    out = E.put_copy_mode(E.CopyModeUpdate(mode="on"), db=db_session, user_id=u.id)
    assert out["mode"] == "on" and CO.mode_on(db_session)
    assert db_session.get(SystemSetting, CO.MODE_KEY).updated_by == u.id
    out = E.put_copy_mode(E.CopyModeUpdate(mode="off"), db=db_session, user_id=u.id)
    assert out["mode"] == "off" and not CO.mode_on(db_session)
    ev = db_session.execute(select(RiskEvent).where(RiskEvent.event_type == "COPY_MODE_CHANGED")
                            .order_by(RiskEvent.id)).scalars().all()
    assert [e.event_payload["after"] for e in ev] == ["on", "off"]


def test_m2_only_copy_enabled_mainnet_subs(db_session, make_user, make_exchange_account, make_strategy):
    u, main, sub = _accounts(db_session, make_user, make_exchange_account)
    p = make_strategy(user=u, exchange_account=main, symbol_str="MAUSDT", status="STAGE1_OPEN")
    c = make_strategy(user=u, exchange_account=sub, symbol_str="MAUSDT", status="STAGE1_OPEN")
    c.copy_parent_id = p.id
    db_session.commit()
    st = E.copy_mode_status(db_session, redis_get=lambda k: b"1" if k.endswith(f":{sub.id}") else None)
    assert [a["id"] for a in st["accounts"]] == [sub.id]
    a = st["accounts"][0]
    assert a["open_children"] == 1 and a["stream_connected"] is True and a["daily_loss_limit"] == "50"
    assert a["label"] == "서브A" and a["kill_switch"] is False
    assert st["primary_account_id"] == main.id and st["warnings"] == []


def test_m3_warnings(db_session, make_user, make_exchange_account):
    from app.models.account_kill_switch import AccountKillSwitch
    from app.core.config import settings
    u = make_user()
    make_exchange_account(user=u, is_testnet=False)
    assert any("복제를 켠 서브계정이 없음" in w for w in E.copy_mode_status(db_session)["warnings"])
    sub = make_exchange_account(user=u, is_testnet=False, copy_enabled=True, copy_capital_ratio=Decimal("1"),
                                is_active=False, hedge_mode_enabled=False)
    db_session.add(AccountKillSwitch(exchange_account_id=sub.id, is_enabled=True))
    db_session.commit()
    old = settings.daily_loss_limit_usdt
    settings.daily_loss_limit_usdt = None
    try:
        w = " | ".join(E.copy_mode_status(db_session, redis_get=lambda k: None)["warnings"])
    finally:
        settings.daily_loss_limit_usdt = old
    for frag in ("손실 한도 없음", "Kill-Switch 켜짐", "스트림 끊김", "계정이 꺼져 있음", "양방향(Hedge) 아님"):
        assert frag in w, frag
    # Redis 를 못 쓰면(redis_get 없음 또는 오류) = 「확인할 수 없음」 경고
    for rg in (None, lambda k: (_ for _ in ()).throw(RuntimeError("redis down"))):
        w2 = " | ".join(E.copy_mode_status(db_session, redis_get=rg)["warnings"])
        assert "스트림 상태를 확인할 수 없음" in w2


def test_ui_and_schema_wired():
    from app.schemas.strategy import StrategyDetailResponse
    assert "copy_parent_id" in StrategyDetailResponse.model_fields
    js = open("app/static/js/accounts-modal.js", encoding="utf-8").read()
    assert "복제 상태 조회 실패 — 켜지 않았습니다" in js and "renderCopyModePanel(accounts, balances)" in js
    assert "'/exchange-accounts/copy-mode', { method: 'PUT', body: { mode: want } }" in js
    # Fix 539: 전체 스위치 = 화면 안 두 번 누르기(브라우저 확인 창이 막히면 조용히 취소되던 일) · 설정은 계정 카드 · 자세한 설명
    assert "confirmCopyMode(true)" in js and "_copyConfirmPending" in js and "자세한 설명" in js
    assert "copyCell" not in js and "복제 (비율·이름)" not in js
    assert "COPY_CONFIRM_MS" in js and js.count("복제 상태 조회 실패 — 켜지 않았습니다") == 2   # Codex: 확인 대기 60초 · 보내기 직전 재조회
    assert "s.copy_parent_id" in open("app/static/js/strategies-list.js", encoding="utf-8").read()


def test_fix539_example_margin_and_soft_warning(db_session, make_user, make_exchange_account):
    from app.core.config import settings
    u, main, sub = _accounts(db_session, make_user, make_exchange_account)
    assert E.copy_mode_status(db_session)["example_parent_margin"] is None            # 설정 없음
    db_session.add(SystemSetting(key="pumpflip_margin_usdt", value="1000.0"))
    sub.daily_loss_limit_usdt = None
    db_session.commit()
    old = settings.daily_loss_limit_usdt
    settings.daily_loss_limit_usdt = 0.0
    try:
        st = E.copy_mode_status(db_session, redis_get=lambda k: b"1")
    finally:
        settings.daily_loss_limit_usdt = old
    assert st["example_parent_margin"] == "1000"
    w = " | ".join(st["warnings"])
    assert "일일 손실 한도 없음" in w and "가족 손실 차단기" in w
