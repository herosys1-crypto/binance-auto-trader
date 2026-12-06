"""거래소 강제청산·외부 청산 손익을 전략 실현 손익에 기록 (Fix 513).

왜: 실현 손익(realized_pnl)은 우리 주문(Order 행)의 체결 이벤트로만 쌓인다. 거래소 강제청산(autoclose-…)이나
사장님이 거래소 앱에서 직접 닫은 체결은 Order 행이 없어 빠진다. 2026-12-04 MYX·DRIFT 강제청산 −4,417.91 / −1,844.13 이
DB 에 −0.56 / −292.50 으로만 남았다(사장님 「강제청산 손익 기록 결함 고쳐줘」 2026-12-07).

어디서: reconcile 워커가 「외부 정리 → STOPPED」 로 바꾸기 직전에 `record_external_close_pnl` 을 부른다.

불변식 (tests/properties/test_pbt_external_close_pnl.py):
  · net == gross − commission(USDT)
  · 우리 주문 orderId·반대 방향·since 이전 체결은 절대 더하지 않는다
  · 같은 체결 id 는 한 번만 · 행 순서와 무관
  · 이미 기록한 orderId 는 다시 더하지 않는다(멱등)
"""
from __future__ import annotations

import logging
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

logger = logging.getLogger(__name__)

EVENT_TYPE = "EXTERNAL_CLOSE_PNL_RECORDED"
LOOKBACK_MS = 7 * 24 * 3600 * 1000      # 바이낸스 userTrades 한 번 조회 최대 7일
PAGE_LIMIT = 1000
MAX_PAGES = 10
_Q = Decimal("0.00000001")


def _dec(v: Any) -> Decimal:
    d = Decimal(str(v))
    if not d.is_finite():
        raise InvalidOperation(v)
    return d


def summarize_external_fills(trades: Iterable[dict], side: str, our_order_ids: set[int], since_ms: int) -> dict:
    """우리 주문이 아닌 같은 방향 체결의 손익 합계 (순수 함수)."""
    seen: set = set()
    n = skipped = 0
    gross = commission = qty = Decimal("0")
    order_ids: set[int] = set()
    first_ms = last_ms = None
    non_usdt_fee = False
    for t in trades or ():
        try:
            if not isinstance(t, dict):
                raise TypeError(t)
            tid = t["id"]
            oid = int(t["orderId"])
            tm = int(t["time"])
            ps = t["positionSide"]
            pnl = _dec(t["realizedPnl"])
            q = _dec(t["qty"])
            fee = _dec(t.get("commission", "0"))
            asset = str(t.get("commissionAsset") or "").upper()
        except (KeyError, TypeError, ValueError, InvalidOperation):
            skipped += 1
            continue
        if ps != side or tm < since_ms or oid in our_order_ids:
            continue
        if tid in seen:
            continue
        seen.add(tid)
        n += 1
        gross += pnl
        qty += q
        if asset == "USDT":
            commission += fee
        else:
            non_usdt_fee = True     # USDT 아닌 수수료는 금액 환산 없이 0 으로 본다 → 표시만
        order_ids.add(oid)
        first_ms = tm if first_ms is None else min(first_ms, tm)
        last_ms = tm if last_ms is None else max(last_ms, tm)
    return {
        "n": n, "order_ids": sorted(order_ids), "gross": gross, "commission": commission,
        "net": gross - commission, "qty": qty, "first_ms": first_ms, "last_ms": last_ms,
        "non_usdt_fee": non_usdt_fee, "skipped": skipped,
    }


def _ms(dt: datetime | None) -> int | None:
    return int(dt.timestamp() * 1000) if dt else None


class IncompleteFetch(RuntimeError):
    """조회가 끝까지 안 됨 — 일부만 더하면 손익이 덜 기록되므로 아무것도 기록하지 않는다."""


def fetch_user_trades(client, symbol: str, start_ms: int, end_ms: int) -> list[dict]:
    """[start, end] 체결을 모두 가져온다. 1000행이 꽉 차면 마지막 time 부터 이어서(같은 ms 누락 방지 · 체결 id 로 중복 제거).
    끝까지 못 받으면(쪽수 한도·한 ms 에 1000건 이상) IncompleteFetch."""
    out: list[dict] = []
    ids: set = set()
    cur = start_ms
    for _ in range(MAX_PAGES):
        page = client._request(
            "GET", "/fapi/v1/userTrades",
            params={"symbol": symbol, "startTime": cur, "endTime": end_ms, "limit": PAGE_LIMIT}, signed=True,
        )
        if not isinstance(page, list):
            raise IncompleteFetch("page not list")
        new = [t for t in page if isinstance(t, dict) and t.get("id") not in ids]
        for t in new:
            ids.add(t.get("id"))
        out.extend(new)
        if len(page) < PAGE_LIMIT:
            return out
        nxt = max(int(t.get("time", cur)) for t in page)
        if not new or nxt <= cur and len(new) < len(page):
            raise IncompleteFetch("stuck at same ms")
        cur = nxt
    raise IncompleteFetch("page limit")


def _already_recorded_order_ids(db, symbol: str) -> set[int]:
    """같은 **심볼**의 어느 전략에든 이미 기록한 외부 orderId — 같은 심볼·방향 전략이 둘 이상이면 강제청산 한 건을
    두 번 더하지 않는다(Gemini 심판). 한 건 전체가 먼저 STOPPED 처리된 전략 하나에 들어간다."""
    from sqlalchemy import select
    from app.models.risk_event import RiskEvent
    from app.models.strategy_instance import StrategyInstance
    got: set[int] = set()
    for payload in db.execute(
        select(RiskEvent.event_payload)
        .join(StrategyInstance, StrategyInstance.id == RiskEvent.strategy_instance_id)
        .where(StrategyInstance.symbol == symbol)
        .where(RiskEvent.event_type == EVENT_TYPE)
    ).scalars():
        for oid in (payload or {}).get("order_ids") or ():
            try:
                got.add(int(oid))
            except (TypeError, ValueError):
                pass
    return got


def record_external_close_pnl(db, client, strategy, *, now_ms: int, lookback_ms: int = LOOKBACK_MS) -> dict | None:
    """외부 체결 손익을 strategy.realized_pnl 에 더하고 RiskEvent 를 남긴다. commit 은 호출자 몫.
    실패하면 None (전략 STOPPED 처리는 그대로 진행돼야 하므로 예외를 밖으로 던지지 않는다)."""
    try:
        from sqlalchemy import select
        from app.models.order import Order
        from app.models.risk_event import RiskEvent

        started = _ms(strategy.started_at) or _ms(strategy.created_at) or 0
        since_ms = max(started, now_ms - int(lookback_ms))
        trades = fetch_user_trades(client, strategy.symbol, since_ms, now_ms)
        with db.begin_nested():   # 조회 실패가 바깥 트랜잭션(STOPPED 처리)을 오염시키지 않게 SAVEPOINT 안에서
            # 같은 심볼의 **모든** 우리 주문 = 다른 전략(같은 심볼·방향) 체결을 외부로 오인하지 않는다 (/duel 감사)
            ours = {
                int(x) for x in db.execute(
                    select(Order.exchange_order_id)
                    .where(Order.symbol == strategy.symbol)
                    .where(Order.exchange_order_id.is_not(None))
                ).scalars()
            }
            ours |= _already_recorded_order_ids(db, strategy.symbol)
        s = summarize_external_fills(trades, strategy.side, ours, since_ms)
        if s["n"] == 0 or s["net"] == 0:
            return s
        old = Decimal(str(strategy.realized_pnl or 0))
        new = (old + s["net"]).quantize(_Q)
        strategy.realized_pnl = new
        if s["net"] < 0:
            cum = Decimal(str(strategy.cumulative_realized_loss or 0))
            strategy.cumulative_realized_loss = (cum + abs(s["net"])).quantize(_Q)
        db.add(RiskEvent(
            strategy_instance_id=strategy.id,
            event_type=EVENT_TYPE,
            severity="WARN",
            title="💥 외부 청산 손익 기록 (강제청산·거래소 앱 청산)",
            message=(f"{strategy.symbol} {strategy.side} — 우리 주문이 아닌 체결 {s['n']}건 "
                     f"(주문 {len(s['order_ids'])}개) 손익 {s['net']:.2f} USDT 를 실현 손익에 더함: {old:.2f} → {new:.2f}"),
            event_payload={
                "order_ids": s["order_ids"], "n": s["n"], "gross": str(s["gross"]),
                "commission": str(s["commission"]), "net": str(s["net"]), "qty": str(s["qty"]),
                "first_ms": s["first_ms"], "last_ms": s["last_ms"], "non_usdt_fee": s["non_usdt_fee"],
                "skipped": s["skipped"], "old_realized": str(old), "new_realized": str(new),
            },
        ))
        logger.warning("[Fix513] #%s %s 외부 청산 손익 %s 기록 (%s → %s, 체결 %d)",
                       strategy.id, strategy.symbol, s["net"], old, new, s["n"])
        return s
    except Exception as e:  # noqa: BLE001 — STOPPED 처리를 막지 않는다
        logger.warning("[Fix513] #%s 외부 청산 손익 조회 실패 (STOPPED 는 계속): %s",
                       getattr(strategy, "id", "?"), type(e).__name__)
        return None
