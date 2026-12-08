"""격리 지갑(isolatedWallet) 값 뽑기 — 미실현 손익을 증거금으로 오인하지 않기 (Fix 529, 2026-12-08).

바이낸스 `/fapi/v2/positionRisk` 의 `isolatedMargin` = `isolatedWallet` + 미실현 손익이다.
이 값을 「사장님이 넣은 증거금」으로 쓰면 이익 구간마다 자본이 부풀어진다
(POWERUSDT #4668: 증거금 1,500 → total_capital 1,856.70, TP1 25% → 30.63% 청산).

DB `positions.isolated_margin` 칸은 출처에 따라 뜻이 다르다:
  - POSITION_RISK_SYNC (reconcile) = isolatedMargin (지갑 + 미실현)
  - ACCOUNT_UPDATE (사용자 스트림)  = iw (지갑)
두 함수 모두 예외를 던지지 않는다 — 모르면 None (호출부가 옛 판정으로 간다).
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

ZERO = Decimal("0")
SOURCE_POSITION_RISK = "POSITION_RISK_SYNC"
SOURCE_ACCOUNT_UPDATE = "ACCOUNT_UPDATE"


def _num(v: Any) -> Decimal | None:
    """유한한 Decimal 만. None·빈 값·NaN·Inf·bool·파싱 실패 = None."""
    if v is None or isinstance(v, bool):
        return None
    try:
        d = v if isinstance(v, Decimal) else Decimal(str(v).strip())
    except (InvalidOperation, ValueError, TypeError):
        return None
    return d if d.is_finite() else None


def wallet_from_position_risk(item: Any) -> Decimal | None:
    """positionRisk 한 항목의 격리 지갑. isolatedWallet → (isolatedMargin − unRealizedProfit) → None."""
    if not isinstance(item, dict):
        return None
    w = _num(item.get("isolatedWallet"))
    if w is None:
        m, u = _num(item.get("isolatedMargin")), _num(item.get("unRealizedProfit"))
        if m is None or u is None:
            return None
        w = m - u
    return w if w >= ZERO else None


def wallet_from_snapshot(*, source: Any, isolated_margin: Any, unrealized_pnl: Any) -> Decimal | None:
    """positions 스냅샷 한 행의 격리 지갑 (> 0 일 때만)."""
    m = _num(isolated_margin)
    if m is None:
        return None
    src = str(source or "")
    if src == SOURCE_POSITION_RISK:
        u = _num(unrealized_pnl)
        if u is None:
            return None
        w = m - u
    elif src == SOURCE_ACCOUNT_UPDATE:
        w = m
    else:
        return None
    return w if w > ZERO else None
