"""Fix 513 속성 — 외부 청산 손익 합계 불변식."""
from __future__ import annotations

from decimal import Decimal

from hypothesis import given, strategies as st

from app.services.external_close_pnl import summarize_external_fills

money = st.decimals(min_value=Decimal("-10000"), max_value=Decimal("10000"), places=8, allow_nan=False, allow_infinity=False)
row = st.fixed_dictionaries({
    "id": st.integers(0, 40),
    "orderId": st.integers(0, 15),
    "time": st.integers(0, 100),
    "positionSide": st.sampled_from(["LONG", "SHORT", "BOTH"]),
    "side": st.sampled_from(["BUY", "SELL"]),
    "qty": st.decimals(min_value=0, max_value=1000, places=3).map(str),
    "price": st.just("1"),
    "realizedPnl": money.map(str),
    "commission": st.decimals(min_value=0, max_value=10, places=8).map(str),
    "commissionAsset": st.sampled_from(["USDT", "USDT", "BNB"]),
})
rows = st.lists(row, max_size=30)
ids = st.sets(st.integers(0, 15), max_size=8)


@given(rows, ids, st.integers(0, 100), st.sampled_from(["LONG", "SHORT"]))
def test_matches_independent_reference(rs, ours, since, side):
    # 독립 기준 집계(필터를 따로 다시 씀)와 대상 id·합계가 모두 같아야 한다 (Gemini 심판: net==gross−fee 만으론 동어반복)
    rs = list({r["id"]: r for r in rs}.values())
    s = summarize_external_fills(rs, side, ours, since)
    want = [r for r in rs if r["positionSide"] == side and r["time"] >= since and r["orderId"] not in ours]
    gross = sum((Decimal(r["realizedPnl"]) for r in want), Decimal(0))
    fee = sum((Decimal(r["commission"]) for r in want if r["commissionAsset"] == "USDT"), Decimal(0))
    assert s["n"] == len(want)
    assert s["order_ids"] == sorted({r["orderId"] for r in want})
    assert (s["gross"], s["commission"], s["net"]) == (gross, fee, gross - fee)
    assert s["qty"] == sum((Decimal(r["qty"]) for r in want), Decimal(0))
    assert s["non_usdt_fee"] == any(r["commissionAsset"] != "USDT" for r in want)


@given(rows, ids, st.integers(0, 100), st.sampled_from(["LONG", "SHORT"]), st.randoms(), st.lists(st.integers(0, 29), max_size=10))
def test_order_and_duplicate_independent(rs, ours, since, side, rnd, dup_idx):
    # 실제 거래소에서 같은 체결 id 는 같은 내용이다 → id 별 한 행으로 만든 뒤, 같은 행을 다시 끼우고 섞어도 결과 동일
    first = {}
    for r in rs:
        first.setdefault(r["id"], r)
    uniq = list(first.values())
    a = summarize_external_fills(uniq, side, ours, since)
    noisy = uniq + [uniq[i] for i in dup_idx if i < len(uniq)]
    rnd.shuffle(noisy)
    b = summarize_external_fills(noisy, side, ours, since)
    assert (a["n"], a["net"], a["order_ids"]) == (b["n"], b["net"], b["order_ids"])


@given(rows, ids, ids, st.integers(0, 100))
def test_wider_ours_never_adds(rs, ours, extra, since):
    rs = list({r["id"]: r for r in rs}.values())   # 실제 체결 id 는 고유 (같은 id·다른 내용은 거래소가 주지 않음)
    a = summarize_external_fills(rs, "LONG", ours, since)
    b = summarize_external_fills(rs, "LONG", ours | extra, since)
    assert b["n"] <= a["n"] and set(b["order_ids"]) <= set(a["order_ids"])


@given(rows, row, ids, st.integers(0, 100))
def test_adding_row_never_reduces_n(rs, extra, ours, since):
    a = summarize_external_fills(rs, "LONG", ours, since)
    b = summarize_external_fills(rs + [extra], "LONG", ours, since)
    assert b["n"] >= a["n"]


bad_row = st.one_of(
    st.none(), st.just({}), st.text(max_size=3),
    row.map(lambda r: {**r, "realizedPnl": "nan"}),
    row.map(lambda r: {**r, "qty": "x"}),
    row.map(lambda r: {k: v for k, v in r.items() if k != "orderId"}),
    row.map(lambda r: {**r, "time": "t"}),
)


@given(rows, st.lists(bad_row, max_size=10), ids, st.integers(0, 100), st.randoms())
def test_broken_rows_are_skipped_not_fatal(rs, bad, ours, since, rnd):
    # 깨진 행을 섞어도 예외 없음 · 결과는 정상 행만 넣은 것과 같음 · 깨진 행 수 = skipped
    rs = list({r["id"]: r for r in rs}.values())
    a = summarize_external_fills(rs, "LONG", ours, since)
    mixed = rs + bad
    rnd.shuffle(mixed)
    b = summarize_external_fills(mixed, "LONG", ours, since)
    assert (a["n"], a["net"], a["order_ids"], a["qty"]) == (b["n"], b["net"], b["order_ids"], b["qty"])
    assert b["skipped"] == len(bad)
