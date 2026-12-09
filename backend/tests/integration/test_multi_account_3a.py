"""🔐 다계정 3a — 주문 키 ≠ 전략 계정 차단 · 계정별 스트림 매칭 · 서브계정 스트림 대상.

불변식:
  A1 전략 계정 키 지문 = 주문 키 지문 ∧ 테스트넷 같음 → 통과, 하나라도 다르면 AccountMismatchError (주문 전에)
  A2 확인 불가(계정 없음·복호화 실패·id 없음) → 옛 동작(통과)
  S1 계정 스트림(account_id 있음)은 다른 계정 전략에 포지션·체결을 붙이지 않는다 · None = 옛 동작
"""
from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

import pytest
from sqlalchemy import select

import app.core.crypto as crypto
from app.models.order import Order
from app.models.position import Position
from app.services import account_guard as AG
from app.services.stream_service import StreamService


@pytest.fixture(autouse=True)
def _fake_decrypt(monkeypatch):
    # 테스트 계정의 api_key_enc 는 "enc:<원문>" — 복호화 = 접두사 떼기. "bad" 는 복호화 실패.
    def dec(v):
        if v == "bad":
            raise ValueError("decrypt")
        return v.split(":", 1)[1] if isinstance(v, str) and ":" in v else v
    monkeypatch.setattr(crypto, "decrypt_text", dec)


@pytest.fixture(autouse=True)
def _no_side_effects(monkeypatch):
    import sys
    import types
    import app.services.stream_service as ss
    monkeypatch.setattr(ss, "_trigger_realtime_reentry_async", lambda: None)
    fake = types.ModuleType("app.workers.auto_bb_breakdown_worker")
    fake._reset_reentry_count = lambda symbol, side: None
    monkeypatch.setitem(sys.modules, "app.workers.auto_bb_breakdown_worker", fake)


# ── A1·A2 계정 대조 ────────────────────────────────────────────────────────
def test_fingerprint_basic():
    assert AG.key_fingerprint("abc") == AG.key_fingerprint(" abc ")
    assert AG.key_fingerprint("abc") != AG.key_fingerprint("abd")
    assert AG.key_fingerprint("") is None and AG.key_fingerprint(None) is None


def test_check_ok_mismatch_testnet(db_session, make_exchange_account, make_strategy):
    a1 = make_exchange_account(api_key_enc="enc:KEY1", is_testnet=False)
    s = make_strategy(exchange_account=a1)
    fp1, fp2 = AG.key_fingerprint("KEY1"), AG.key_fingerprint("KEY2")
    assert AG.check_strategy_account(db_session, s, key_fp=fp1, is_testnet=False) == "ok"
    with pytest.raises(AG.AccountMismatchError):
        AG.check_strategy_account(db_session, s, key_fp=fp2, is_testnet=False)
    with pytest.raises(AG.AccountMismatchError):   # 같은 키라도 테스트넷 여부가 다르면 다른 환경
        AG.check_strategy_account(db_session, s, key_fp=fp1, is_testnet=True)


def test_check_unknown_is_old_behavior(db_session, make_exchange_account, make_strategy):
    bad = make_exchange_account(api_key_enc="bad", is_testnet=False)
    s = make_strategy(exchange_account=bad)
    assert AG.check_strategy_account(db_session, s, key_fp=AG.key_fingerprint("X"), is_testnet=False) == "unknown"

    class _S:
        id, exchange_account_id = 1, None
    assert AG.check_strategy_account(db_session, _S(), key_fp="x", is_testnet=False) == "unknown"

    class _S2:
        id, exchange_account_id = 1, 999_999
    assert AG.check_strategy_account(db_session, _S2(), key_fp="x", is_testnet=False) == "unknown"
    assert AG.check_strategy_account(db_session, _S2(), key_fp=None, is_testnet=False) == "unknown"


def test_cache_reads_account_once(db_session, make_exchange_account, make_strategy):
    a1 = make_exchange_account(api_key_enc="enc:KEY1", is_testnet=False)
    s = make_strategy(exchange_account=a1)
    cache: dict = {}
    AG.check_strategy_account(db_session, s, key_fp=AG.key_fingerprint("KEY1"), is_testnet=False, cache=cache)
    assert a1.id in cache
    with patch.object(crypto, "decrypt_text", side_effect=AssertionError("다시 읽음")):
        AG.check_strategy_account(db_session, s, key_fp=AG.key_fingerprint("KEY1"), is_testnet=False, cache=cache)


def test_execution_service_blocks_wrong_account_before_any_order(db_session, make_exchange_account, make_strategy):
    from app.services.execution_service import ExecutionService
    main_acc = make_exchange_account(api_key_enc="enc:MAIN", is_testnet=False)
    sub_acc = make_exchange_account(api_key_enc="enc:SUB", is_testnet=False)
    sub_strategy = make_strategy(exchange_account=sub_acc, status="READY")
    svc = ExecutionService(db_session, api_key="MAIN", api_secret="s", is_testnet=False)   # 주 계정 키
    with patch.object(svc.client, "_request", side_effect=AssertionError("거래소 호출됨")):
        for call in (lambda: svc.start_stage1(sub_strategy.id),
                     lambda: svc.trigger_next_stage(sub_strategy.id, 2),
                     lambda: svc.enter_stage_at_market(sub_strategy.id, 2),
                     lambda: svc._emergency_close_position_locked(sub_strategy.id, quantity=Decimal("1")),   # 락 안쪽(실제 청산 본체)
                     lambda: svc.add_position_margin(sub_strategy.id, amount=Decimal("1"))):
            with pytest.raises(AG.AccountMismatchError):
                call()
    ok = ExecutionService(db_session, api_key="SUB", api_secret="s", is_testnet=False)
    assert ok.strategy_repo.get_strategy(sub_strategy.id).id == sub_strategy.id   # 맞는 키는 통과
    assert main_acc.id != sub_acc.id


def test_repo_wrapper_passes_other_methods(db_session):
    class _Inner:
        def get_strategy(self, i):
            return None

        def other(self):
            return 42
    w = AG.AccountCheckedStrategyRepo(_Inner(), db_session, key_fp="x", is_testnet=False)
    assert w.get_strategy(1) is None and w.other() == 42


# ── S1 계정별 스트림 ────────────────────────────────────────────────────────
def _acct_update(symbol, ps, pa="-1", ep="10"):
    return {"e": "ACCOUNT_UPDATE", "a": {"m": "ORDER", "B": [], "P": [
        {"s": symbol, "pa": pa, "ep": ep, "up": "0", "mt": "isolated", "iw": "1", "ps": ps}]}}


def _positions(db, sid):
    return db.execute(select(Position).where(Position.strategy_instance_id == sid)).scalars().all()


def test_account_update_matches_only_own_account(db_session, make_exchange_account, make_strategy):
    a1 = make_exchange_account(api_key_enc="enc:A", is_testnet=False)
    a2 = make_exchange_account(api_key_enc="enc:B", is_testnet=False)
    main_s = make_strategy(exchange_account=a1, symbol_str="ABCUSDT", side="SHORT")
    sub_s = make_strategy(exchange_account=a2, symbol_str="ABCUSDT", side="SHORT")   # 더 늦게 만듦 = id 더 큼
    assert sub_s.id > main_s.id
    StreamService(db_session, account_id=a1.id).handle_account_update(_acct_update("ABCUSDT", "SHORT"))
    assert len(_positions(db_session, main_s.id)) == 1 and len(_positions(db_session, sub_s.id)) == 0
    StreamService(db_session, account_id=a2.id).handle_account_update(_acct_update("ABCUSDT", "SHORT"))
    assert len(_positions(db_session, sub_s.id)) == 1
    # 옛 동작(account_id None) = 계정 조건 없이 가장 최근 것
    StreamService(db_session).handle_account_update(_acct_update("ABCUSDT", "SHORT"))
    assert len(_positions(db_session, sub_s.id)) == 2


def test_order_event_from_other_account_ignored(db_session, make_exchange_account, make_strategy):
    a1 = make_exchange_account(api_key_enc="enc:A", is_testnet=False)
    a2 = make_exchange_account(api_key_enc="enc:B", is_testnet=False)
    sub_s = make_strategy(exchange_account=a2, symbol_str="XYZUSDT", side="SHORT")
    o = Order(strategy_instance_id=sub_s.id, stage_no=1, purpose="ENTRY", symbol="XYZUSDT", side="SELL",
              position_side="SHORT", order_type="MARKET", time_in_force=None, client_order_id="t-3a-1",
              exchange_order_id="1", orig_qty=Decimal("1"), executed_qty=Decimal("0"), status="NEW")
    db_session.add(o)
    db_session.commit()
    ev = {"e": "ORDER_TRADE_UPDATE", "o": {"c": "t-3a-1", "i": "1", "s": "XYZUSDT", "S": "SELL", "ps": "SHORT",
                                            "o": "MARKET", "X": "FILLED", "x": "TRADE", "q": "1", "z": "1", "ap": "10"}}
    StreamService(db_session, account_id=a1.id).handle_order_trade_update(ev)
    db_session.refresh(o)
    assert o.status == "NEW" and o.executed_qty == Decimal("0")   # 주 계정 스트림은 서브 주문을 건드리지 않음


# ── 서브계정 스트림 대상 ────────────────────────────────────────────────────
def test_sub_stream_accounts_filter(db_session, make_exchange_account):
    from app.workers.run_user_stream import sub_stream_accounts
    p = make_exchange_account(api_key_enc="enc:P", is_testnet=False, copy_enabled=True)
    ok = make_exchange_account(api_key_enc="enc:O", is_testnet=False, copy_enabled=True)
    make_exchange_account(api_key_enc="enc:N", is_testnet=False, copy_enabled=False)        # 복제 끔
    make_exchange_account(api_key_enc="enc:T", is_testnet=True, copy_enabled=True)          # 테스트넷
    make_exchange_account(api_key_enc="enc:I", is_testnet=False, copy_enabled=True, is_active=False)
    make_exchange_account(api_key_enc="enc:H", is_testnet=False, copy_enabled=True, hedge_mode_enabled=False)
    ids = [a.id for a in sub_stream_accounts(db_session, p.id)]
    assert ids == [ok.id]   # 주 계정 제외


def test_db_error_is_not_swallowed():
    class _BadDB:
        def get(self, *a):
            raise RuntimeError("db down")

    class _S:
        id, exchange_account_id = 1, 1
    with pytest.raises(RuntimeError):
        AG.check_strategy_account(_BadDB(), _S(), key_fp="x", is_testnet=False)


def test_bytes_key_fingerprint():
    assert AG.key_fingerprint(b"KEY1") == AG.key_fingerprint("KEY1")
    assert AG.key_fingerprint(b"\xff\xfe") is None


def test_sub_stream_close_does_not_touch_primary_reentry(db_session, make_exchange_account, make_strategy, monkeypatch):
    """서브 스트림의 전량 청산은 주 계정 공용 재진입 카운터·실시간 재진입을 부르지 않는다."""
    import sys
    import app.services.stream_service as ss
    calls = []
    monkeypatch.setattr(ss, "_trigger_realtime_reentry_async", lambda: calls.append("rt"))
    sys.modules["app.workers.auto_bb_breakdown_worker"]._reset_reentry_count = lambda s, d: calls.append("reset")
    a2 = make_exchange_account(api_key_enc="enc:B", is_testnet=False)
    s = make_strategy(exchange_account=a2, symbol_str="QQQUSDT", side="SHORT", current_position_qty=Decimal("-1"),
                      avg_entry_price=Decimal("10"), realized_pnl=Decimal("5"))
    o = Order(strategy_instance_id=s.id, stage_no=None, purpose="EXIT", symbol="QQQUSDT", side="BUY",
              position_side="SHORT", order_type="MARKET", time_in_force=None, client_order_id="t-3a-exit",
              exchange_order_id="9", orig_qty=Decimal("1"), executed_qty=Decimal("0"), status="NEW")
    db_session.add(o)
    db_session.commit()
    ev = {"e": "ORDER_TRADE_UPDATE", "o": {"c": "t-3a-exit", "i": "9", "s": "QQQUSDT", "S": "BUY", "ps": "SHORT",
                                            "o": "MARKET", "X": "FILLED", "x": "TRADE", "q": "1", "z": "1", "ap": "9"}}
    with patch.object(StreamService, "_fetch_actual_position_qty", return_value=Decimal("0")):
        StreamService(db_session, account_id=a2.id, is_primary=False).handle_order_trade_update(ev)
    db_session.refresh(o)
    assert o.status == "FILLED"          # 자기 계정 주문은 정상 처리
    assert calls == []                   # 주 계정 공용 상태는 안 건드림


def test_consumer_stop_ends_loop():
    from app.workers.binance_user_stream_consumer import BinanceUserStreamConsumer, HEALTH_KEY_USER_STREAM
    c = BinanceUserStreamConsumer(api_key="k", api_secret="s", is_testnet=False, ws_base_url="wss://x",
                                  account_id=5, health_key="health:user_stream:connected:5")
    assert c.is_primary is False
    c.stop()
    c.start()   # _stopped 면 바로 끝난다(거래소 호출 없음)
    p = BinanceUserStreamConsumer(api_key="k", api_secret="s", is_testnet=False, ws_base_url="wss://x")
    assert p.is_primary is True and p.health_key == HEALTH_KEY_USER_STREAM


def test_fix539_sub_health_keys_only_connected():
    """Fix 539: 조용할 때도 서브 연결 표시를 30초마다 갱신 — 실제로 열린 스트림만(끊김·멈춤은 빼서 60초 뒤 사라지게)."""
    from app.workers import run_user_stream as RUS

    class _C:
        def __init__(self, ok):
            self.ok = ok

        def is_connected(self):
            if self.ok is None:
                raise RuntimeError("x")
            return self.ok
    keys = RUS.sub_health_keys({5: _C(True), 7: _C(False), 9: _C(None)})
    assert keys == ["health:user_stream:connected:5"]


def test_fix539_consumer_is_connected_flag():
    from app.workers.binance_user_stream_consumer import BinanceUserStreamConsumer as BC
    c = BC.__new__(BC)
    c.ws_open, c._stopped = False, False
    assert c.is_connected() is False
    c.ws_open = True
    assert c.is_connected() is True
    c._stopped = True
    assert c.is_connected() is False
