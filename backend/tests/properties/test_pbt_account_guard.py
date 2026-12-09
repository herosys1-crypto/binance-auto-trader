"""🔐 다계정 3a 속성 — A1 키·환경이 모두 같을 때만 통과, 다르면 반드시 예외 · A2 확인 불가 = 통과(옛 동작)."""
from __future__ import annotations

import app.core.crypto as crypto
from hypothesis import given, strategies as st

from app.services import account_guard as AG


class _Acc:
    def __init__(self, enc, testnet):
        self.api_key_enc, self.is_testnet = enc, testnet


class _DB:
    def __init__(self, acc):
        self.acc = acc

    def get(self, model, i):
        return self.acc


class _S:
    id, exchange_account_id = 7, 3


keys = st.text(min_size=1, max_size=40).filter(lambda s: s.strip())


@given(keys, keys, st.booleans(), st.booleans())
def test_a1_ok_iff_same_key_and_env(acc_key, order_key, acc_tn, order_tn):
    orig = crypto.decrypt_text
    crypto.decrypt_text = lambda v: v
    try:
        same = acc_key.strip() == order_key.strip() and acc_tn == order_tn
        try:
            r = AG.check_strategy_account(_DB(_Acc(acc_key, acc_tn)), _S(), key_fp=AG.key_fingerprint(order_key), is_testnet=order_tn)
            assert same and r == "ok"
        except AG.AccountMismatchError:
            assert not same
    finally:
        crypto.decrypt_text = orig


@given(keys, st.booleans())
def test_a2_unknown_never_raises(order_key, tn):
    assert AG.check_strategy_account(_DB(None), _S(), key_fp=AG.key_fingerprint(order_key), is_testnet=tn) == "unknown"
    orig = crypto.decrypt_text

    def boom(v):
        raise ValueError("x")
    crypto.decrypt_text = boom
    try:
        assert AG.check_strategy_account(_DB(_Acc("e", tn)), _S(), key_fp=AG.key_fingerprint(order_key), is_testnet=tn) == "unknown"
    finally:
        crypto.decrypt_text = orig


@given(st.one_of(st.none(), st.text(max_size=5)), st.booleans())
def test_a2_blank_or_missing_order_key_never_raises(order_key, tn):
    """주문 키가 비었거나 없으면(지문 없음) 대조 불가 = 옛 동작 — 예외 없이 'unknown'."""
    if order_key is not None and order_key.strip():
        return
    assert AG.key_fingerprint(order_key) is None
    assert AG.check_strategy_account(_DB(_Acc("k", tn)), _S(), key_fp=AG.key_fingerprint(order_key), is_testnet=tn) == "unknown"


@given(st.one_of(st.none(), st.integers(1, 5)), st.one_of(st.none(), st.integers(1, 5)))
def test_s1_stream_attaches_only_own_account(stream_acc, strategy_acc):
    """S1: 계정 스트림은 다른 계정 전략을 「남의 것」으로 본다 · 스트림 계정 없음 = 옛 동작(아무것도 거르지 않음)."""
    from app.services.stream_service import StreamService

    class _St:
        exchange_account_id = strategy_acc
    svc = StreamService(None, account_id=stream_acc)
    assert svc._other_account(_St()) == (stream_acc is not None and strategy_acc != stream_acc)
    assert svc._other_account(None) is False
