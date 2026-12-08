"""👤 Fix 529 (2026-12-08 사장님 「A로 진행」) — 실계정 여러 개 등록 대비 「주 계정」 한 곳.

배경: 사장님이 서브계정 1~2개를 더 등록해 같은 전략을 복제 주문하려 한다(다계정 A안).
자동 진입 워커들은 「실계정은 1개」로 가정하고 `scalar_one_or_none()` / 정렬 없는 `.first()` 로 계정을 골랐다
→ 실계정이 2개가 되는 순간 예외로 멈추거나(38곳) 어느 계정인지 바뀔 수 있었다(9곳).

규칙 (이 모듈이 유일한 진실):
  · 주 계정 = 실계정(is_testnet False, binance) 중 **id 가장 작은 것** — 새로 등록한 계정(id 더 큼)은 주 계정이 되지 않는다.
  · 주 계정이 꺼져 있으면(is_active False) **None** — 다른 실계정으로 넘어가지 않는다(서브계정에서 갑자기 자동 주문 금지, fail-closed).
  · DB 오류는 그대로 올린다(호출자의 기존 처리 유지).
서브계정 주문은 다음 단계(복제 주문)에서 계정별 켜기 칸을 거쳐서만 나간다.
코드 곳곳의 `exchange_account_id=1` 하드코딩은 주 계정이 1 인 지금과 일치한다(Fix 529 시험이 지킨다).
"""
from __future__ import annotations

from typing import Any


def primary_account(db: Any):
    """주 계정 ExchangeAccount 또는 None (없음·꺼짐)."""
    from sqlalchemy import select
    from app.models.exchange_account import ExchangeAccount as E
    acc = db.execute(
        select(E).where(E.is_testnet.is_(False), E.exchange_name == "binance").order_by(E.id.asc()).limit(1)
    ).scalars().first()
    if acc is None or not bool(acc.is_active):
        return None
    return acc


def primary_account_id(db: Any) -> int | None:
    acc = primary_account(db)
    return None if acc is None else int(acc.id)
