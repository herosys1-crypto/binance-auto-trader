"""🔐 다계정 3a (2026-12-09 사장님 「3a부터 진행해주고」) — 주문 키와 전략 계정이 같은지 확인한다.

왜: ExecutionService 는 API 키를 받기만 하고, 그 키가 전략(StrategyInstance.exchange_account_id)의 계정 키인지 보지 않았다.
    서브계정 복제(3b)가 들어오면 「DB 는 서브 전략인데 주문은 주 계정 키로」가 오류 없이 나갈 수 있다.

규칙 (이 모듈이 유일한 진실):
  · 확실히 다르면 막는다: 전략 계정의 API 키 지문(sha256) ≠ 주문 키 지문, 또는 테스트넷 여부가 다름 → AccountMismatchError.
    진입·추가·청산·증거금 모두 — 엉뚱한 계정에 보내는 청산도 잘못된 주문이다.
  · 확인할 수 없으면(계정 행 없음·복호화 실패·키 없음·계정 id 없음) 옛 동작(통과) + 경고.
    DB 오류는 삼키지 않고 올린다(깨진 트랜잭션으로 주문이 나가 기록이 사라지지 않게) — 지금은 실계정 1개라
    확인 실패로 청산까지 막는 쪽이 더 위험하다. (확실한 불일치만 막는 것이 이 단계의 목표)
  · 키 원문은 저장·로그하지 않는다(지문 앞 8자도 쓰지 않음).
"""
from __future__ import annotations

import hashlib
import logging
from typing import Any

logger = logging.getLogger(__name__)


class AccountMismatchError(RuntimeError):
    """전략 계정과 주문 키 계정이 다르다 — 주문을 내지 않는다."""


def key_fingerprint(api_key: Any) -> str | None:
    if isinstance(api_key, (bytes, bytearray)):
        try:
            api_key = bytes(api_key).decode("utf-8")
        except UnicodeDecodeError:
            return None
    if not isinstance(api_key, str) or not api_key.strip():
        return None
    return hashlib.sha256(api_key.strip().encode("utf-8")).hexdigest()


def check_strategy_account(
    db: Any, strategy: Any, *, key_fp: str | None, is_testnet: bool, cache: dict | None = None,
) -> str:
    """'ok' | 'unknown' 를 돌려주고, 확실히 다르면 AccountMismatchError.

    cache: 같은 ExecutionService 안에서 계정별 (지문, 테스트넷) 을 한 번만 읽기 위한 dict.
    """
    acc_id = getattr(strategy, "exchange_account_id", None)
    if acc_id is None or key_fp is None:
        logger.warning("[3a] 전략 #%s 계정 대조 불가(계정 id 또는 주문 키 없음) — 생략(옛 동작)", getattr(strategy, "id", "?"))
        return "unknown"
    cached = cache.get(acc_id) if cache is not None else None
    if cached is None:
        from app.core import crypto
        from app.models.exchange_account import ExchangeAccount
        # DB 오류는 삼키지 않는다 — 주문 세션 트랜잭션이 깨진 채 거래소로 나가면 「거래소엔 주문, DB 엔 기록 없음」이 된다.
        acc = db.get(ExchangeAccount, acc_id)
        if acc is None:
            logger.warning("[3a] 전략 #%s 계정 #%s 행 없음 — 계정 대조 생략(옛 동작)", getattr(strategy, "id", "?"), acc_id)
            return "unknown"
        try:
            cached = (key_fingerprint(crypto.decrypt_text(acc.api_key_enc)), bool(acc.is_testnet))
        except Exception as e:  # noqa: BLE001 — 복호화 실패는 옛 동작
            logger.warning("[3a] 전략 #%s 계정 #%s 대조 실패 — 생략(옛 동작): %s",
                           getattr(strategy, "id", "?"), acc_id, type(e).__name__)
            return "unknown"
        if cache is not None:
            cache[acc_id] = cached
    acc_fp, acc_testnet = cached
    if acc_fp is None:
        logger.warning("[3a] 전략 #%s 계정 #%s 키 지문 없음 — 생략(옛 동작)", getattr(strategy, "id", "?"), acc_id)
        return "unknown"
    if acc_fp != key_fp or acc_testnet != bool(is_testnet):
        raise AccountMismatchError(
            f"전략 #{getattr(strategy, 'id', '?')} 은 계정 #{acc_id} 인데 다른 계정 키로 주문하려 함 — 주문 안 함"
        )
    return "ok"


class AccountCheckedStrategyRepo:
    """StrategyRepository 를 감싸 get_strategy 때마다 계정을 대조한다(나머지 메서드는 그대로 넘긴다).

    ExecutionService 의 진입·단계·추가·청산·증거금 경로가 모두 strategy_repo.get_strategy 를 지나므로 한 곳에서 막힌다.
    """

    def __init__(self, inner: Any, db: Any, *, key_fp: str | None, is_testnet: bool) -> None:
        self._inner = inner
        self._db = db
        self._key_fp = key_fp
        self._is_testnet = bool(is_testnet)
        self._cache: dict = {}

    def get_strategy(self, strategy_id: int, *args, **kwargs):
        strategy = self._inner.get_strategy(strategy_id, *args, **kwargs)
        if strategy is not None:
            check_strategy_account(self._db, strategy, key_fp=self._key_fp, is_testnet=self._is_testnet, cache=self._cache)
        return strategy

    def __getattr__(self, name: str):
        return getattr(self._inner, name)
