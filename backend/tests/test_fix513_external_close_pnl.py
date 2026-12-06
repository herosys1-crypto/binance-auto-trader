"""Fix 513 — 거래소 강제청산·외부 청산 손익을 실현 손익에 기록."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import app.services.external_close_pnl as X

T0 = 1796414400000  # 2026-12-04 20:00 UTC


def tr(i, oid, t, pnl, fee="0", ps="LONG", side="SELL", qty="1", asset="USDT"):
    return {"id": i, "orderId": oid, "time": t, "positionSide": ps, "side": side, "qty": qty,
            "price": "1", "realizedPnl": pnl, "commission": fee, "commissionAsset": asset}


def myx_trades():
    # 우리 매수 (orderId 1~11) + 강제청산 매도 (orderId 999) — 2026-12-04 MYX 실측 금액
    ours = [tr(i, i, T0 + i, "0", "0.5", side="BUY") for i in range(1, 12)]
    return ours + [tr(100, 999, T0 + 9_437_000, "-4416.33708000", "1.57687198", qty="191423")]


def test_myx_real_case_net():
    s = X.summarize_external_fills(myx_trades(), "LONG", set(range(1, 12)), T0)
    assert s["n"] == 1 and s["order_ids"] == [999]
    assert s["net"] == Decimal("-4417.91395198")
    assert s["qty"] == Decimal("191423")


def test_filters_side_since_ours_and_dup():
    rows = [
        tr(1, 50, T0, "-10", "1"),               # 대상
        tr(1, 50, T0, "-10", "1"),               # 같은 체결 id 중복 → 한 번만
        tr(2, 51, T0, "-5", ps="SHORT"),         # 반대 방향
        tr(3, 52, T0 - 1, "-7"),                 # since 이전
        tr(4, 7, T0, "-3"),                      # 우리 주문
        {"id": 5, "orderId": "x"},               # 깨진 행
        tr(6, 53, T0, "nan"),                    # 숫자 아님(NaN)
    ]
    s = X.summarize_external_fills(rows, "LONG", {7}, T0)
    assert s["n"] == 1 and s["net"] == Decimal("-11") and s["skipped"] == 2


def test_non_usdt_fee_flag():
    s = X.summarize_external_fills([tr(1, 5, T0, "2", "0.001", asset="BNB")], "LONG", set(), T0)
    assert s["commission"] == 0 and s["net"] == Decimal("2") and s["non_usdt_fee"] is True
    s0 = X.summarize_external_fills([tr(1, 5, T0, "2", "0", asset="BNB")], "LONG", set(), T0)
    assert s0["non_usdt_fee"] is True       # 금액 0 이어도 USDT 아니면 표시 (/duel 감사)


def test_empty():
    s = X.summarize_external_fills([], "LONG", set(), 0)
    assert s["n"] == 0 and s["net"] == 0 and s["order_ids"] == []


# ---- IO 함수 ----
class _Res:
    def __init__(self, vals):
        self._v = vals

    def scalars(self):
        return iter(self._v)


class FakeDB:
    def __init__(self, our_ids, events):
        self.our_ids, self.events, self.added, self._n = our_ids, events, [], 0

    def execute(self, _stmt):
        self._n += 1
        return _Res(self.our_ids if self._n % 2 == 1 else [e.event_payload for e in self.events])

    def begin_nested(self):
        import contextlib
        return contextlib.nullcontext()

    def add(self, obj):
        self.added.append(obj)
        if getattr(obj, "event_type", None) == X.EVENT_TYPE:
            self.events.append(obj)


class FakeClient:
    def __init__(self, pages=None, exc=None):
        self.pages, self.exc, self.calls = list(pages or []), exc, []

    def _request(self, method, path, *, params=None, signed=False):
        self.calls.append(dict(params))
        if self.exc:
            raise self.exc
        return self.pages.pop(0) if self.pages else []


def strat():
    return SimpleNamespace(id=4533, symbol="MYXUSDT", side="LONG", realized_pnl=Decimal("-0.56"),
                           cumulative_realized_loss=Decimal("0"),
                           started_at=datetime(2026, 12, 1, tzinfo=timezone.utc), created_at=None)


def test_record_adds_and_is_idempotent():
    st, db = strat(), FakeDB(list(range(1, 12)), [])
    now = T0 + 10_000_000
    s = X.record_external_close_pnl(db, FakeClient([myx_trades()]), st, now_ms=now)
    assert s["net"] == Decimal("-4417.91395198")
    assert st.realized_pnl == Decimal("-4418.47395198")
    assert st.cumulative_realized_loss == Decimal("4417.91395198")
    assert len(db.events) == 1 and db.events[0].event_payload["order_ids"] == [999]
    # 두 번째 호출: 이미 기록한 orderId 999 는 다시 더하지 않는다
    s2 = X.record_external_close_pnl(db, FakeClient([myx_trades()]), st, now_ms=now)
    assert s2["n"] == 0 and st.realized_pnl == Decimal("-4418.47395198") and len(db.events) == 1


def test_record_api_failure_returns_none_and_keeps_values():
    st, db = strat(), FakeDB([], [])
    assert X.record_external_close_pnl(db, FakeClient(exc=RuntimeError("418")), st, now_ms=T0) is None
    assert st.realized_pnl == Decimal("-0.56") and db.added == []


def test_window_is_capped_at_7_days():
    st, db = strat(), FakeDB([], [])
    st.started_at = datetime(2026, 9, 19, tzinfo=timezone.utc)
    cli = FakeClient([[]])
    now = T0
    X.record_external_close_pnl(db, cli, st, now_ms=now)
    assert cli.calls[0]["startTime"] == now - X.LOOKBACK_MS and cli.calls[0]["endTime"] == now


def test_pagination_continues_when_page_full(monkeypatch):
    monkeypatch.setattr(X, "PAGE_LIMIT", 2)
    p1 = [tr(1, 9, T0, "-1"), tr(2, 9, T0 + 5, "-1")]
    p2 = [tr(2, 9, T0 + 5, "-1"), tr(3, 9, T0 + 6, "-1")]   # 경계 시각 겹침 → id 로 중복 제거
    p3 = [tr(4, 9, T0 + 7, "-1")]
    cli = FakeClient([p1, p2, p3])
    got = X.fetch_user_trades(cli, "MYXUSDT", T0, T0 + 100)
    assert [t["id"] for t in got] == [1, 2, 3, 4]
    assert cli.calls[1]["startTime"] == T0 + 5


def test_reconcile_calls_record_before_stopped_only_for_external():
    src = open("app/workers/reconcile_worker.py", encoding="utf-8").read()
    assert src.count("        _record_external_close(db, client, strategy)") == 2  # 호출 2곳 (정의 줄 제외)
    assert "if not _is_stopping:\r\n                        _record_external_close" in open(
        "app/workers/reconcile_worker.py", "rb").read().decode("utf-8")


def test_crlf_preserved():
    b = open("app/workers/reconcile_worker.py", "rb").read()
    assert b.count(b"\n") == b.count(b"\r\n")


def test_incomplete_fetch_records_nothing(monkeypatch):
    # 한 ms 에 한 쪽 이상 몰려 끝까지 못 받으면 일부만 더하지 않는다 → None, 값 불변
    monkeypatch.setattr(X, "PAGE_LIMIT", 2)
    same = [tr(1, 9, T0, "-1"), tr(2, 9, T0, "-1")]
    st, db = strat(), FakeDB([], [])
    assert X.record_external_close_pnl(db, FakeClient([same, same]), st, now_ms=T0 + 10) is None
    assert st.realized_pnl == Decimal("-0.56") and db.added == []


def test_page_limit_exhausted_is_incomplete(monkeypatch):
    monkeypatch.setattr(X, "PAGE_LIMIT", 1)
    monkeypatch.setattr(X, "MAX_PAGES", 3)
    pages = [[tr(i, 9, T0 + i, "-1")] for i in range(1, 5)]
    import pytest
    with pytest.raises(X.IncompleteFetch):
        X.fetch_user_trades(FakeClient(pages), "MYXUSDT", T0, T0 + 100)


def test_two_strategies_same_symbol_count_liquidation_once():
    # 같은 심볼·방향 전략 둘(S1·S2)이 같은 강제청산을 각각 STOPPED 처리 → 손실은 한 번만 (Gemini 심판)
    events = []                                   # 심볼 단위로 공유되는 이벤트 저장소
    s1, s2 = strat(), strat()
    s2.id = 4534
    now = T0 + 10_000_000
    X.record_external_close_pnl(FakeDB(list(range(1, 12)), events), FakeClient([myx_trades()]), s1, now_ms=now)
    X.record_external_close_pnl(FakeDB(list(range(1, 12)), events), FakeClient([myx_trades()]), s2, now_ms=now)
    assert s1.realized_pnl == Decimal("-4418.47395198") and s2.realized_pnl == Decimal("-0.56")
    assert len(events) == 1
