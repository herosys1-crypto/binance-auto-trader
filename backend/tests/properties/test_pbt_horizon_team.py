"""기간별 팀 가상 계좌의 불변식 H1~H5 (services/horizon_team.py)."""
import pytest
from hypothesis import given, strategies as st

from app.services import horizon_team as T

H, S, D0 = 3_600_000, T.START, T.START // T.D1
roi = st.one_of(st.none(), st.just(float("nan")), st.floats(-100, 300))


@st.composite
def books(draw):
    out = []
    for i in range(draw(st.integers(0, 25))):
        a = draw(st.integers(-5, 200)); b = draw(st.one_of(st.none(), st.integers(-2, 90)))
        out.append({"id": i, "group": draw(st.sampled_from(["short", "mid"])), "symbol": draw(st.sampled_from("ABC")), "side": draw(st.sampled_from([1, -1])), "entry_t": S + a * H, "entry": draw(st.sampled_from([1.0] * 9 + [0.0, float("nan")])),
                    "end": None if b is None else S + (a + b) * H, "roi": draw(roi)})
    days = draw(st.dictionaries(st.integers(D0 - 1, D0 + 9), st.one_of(st.none(), st.floats(-.3, .3)), max_size=11))
    cfg = {"capital": draw(st.sampled_from([100.0, 10_000.0])), "pct": draw(st.floats(.1, 20)), "slots": draw(st.integers(1, 4)), "loss_pct": draw(st.floats(1, 90))}
    return out, days, cfg, draw(st.integers(0, 260)), draw(st.one_of(st.none(), st.integers(0, 200)))


def run(x, d, c, n, h): return T.replay(x, d, c, S, S + n * H, halt_at=None if h is None else S + h * H)


@given(books())
def test_h1_cash_is_capital_plus_parts(b):
    a = run(*b)
    assert a["cash"] == pytest.approx(b[2]["capital"] + sum(a["parts"].values()), rel=1e-9, abs=1e-6)


@given(books(), st.randoms())
def test_h2_order_of_records_does_not_matter(b, rnd):
    x = list(b[0]); rnd.shuffle(x)
    assert repr(run(x, *b[1:])) == repr(run(*b))


@given(books(), st.integers(0, 260))
def test_h3_past_curve_never_changes(b, m):
    x, d, c, n, h = b
    lo, hi = run(x, d, c, min(m, n), h), run(x, d, c, max(m, n), h)
    assert hi["curve"][:len(lo["curve"])] == lo["curve"]
    if lo["halted_at"] is not None:
        assert hi["halted_at"] == lo["halted_at"]


@given(books())
def test_h4_slots_and_halt(b):
    x, d, c, n, h = b
    full = run(*b)
    for k in range(0, n + 1):
        a = run(x, d, c, k, h)
        for g in ("short", "mid"):
            assert sum(o["group"] == g for o in a["open"]) <= c["slots"]
        if full["halted_at"] is not None:
            assert all(o["entry_t"] <= full["halted_at"] for o in a["open"])
    seen = sum(v[k] for v in full["count"].values() for k in ("closed", "full", "halted", "bad")) + len(full["open"])
    assert seen == sum(S <= t["entry_t"] <= S + n * H for t in x)               # 모든 거래가 정확히 한 곳에 세어진다


@given(books(), st.sampled_from([2.0, 8.0]))
def test_h5_scales_with_capital(b, k):
    a, z = run(*b), run(b[0], b[1], {**b[2], "capital": b[2]["capital"] * k}, b[3], b[4])
    assert z["cash"] == pytest.approx(a["cash"] * k) and z["halted_at"] == a["halted_at"] and [o["usdt"] for o in z["open"]] == pytest.approx([o["usdt"] * k for o in a["open"]])


px = st.floats(1e-6, 1e6)
opened = st.lists(st.fixed_dictionaries({"symbol": st.sampled_from("ABCDE"), "side": st.sampled_from([1, -1]), "entry": px, "usdt": st.floats(0, 1e6)}), max_size=12)
bad = st.sampled_from([None, 0, -1.0, float("nan"), float("inf"), "x"])
marks = st.dictionaries(st.sampled_from("ABCDE"), st.one_of(px, bad), max_size=5)


def up(rows, m, **kw): return T.unrealized([{**r, **{k: f(r) for k, f in kw.items()}} for r in rows], m)


@given(opened, marks)
def test_h6_unrealized_matches_the_formula_and_reports_missing(rows, m):
    good = {k: v for k, v in m.items() if isinstance(v, float) and 0 < v < float("inf")}
    total, miss = up(rows, m)
    want = [r["usdt"] * (r["side"] * (good[r["symbol"]] / r["entry"] - 1) - .002) for r in rows if r["symbol"] in good]
    assert total == pytest.approx(sum(want), rel=1e-9, abs=1e-6 + 1e-9 * sum(map(abs, want)))
    assert miss == sorted({r["symbol"] for r in rows} - set(good))


@given(opened, marks, st.sampled_from([2.0, 10.0]))
def test_h6_unrealized_scale_sign_and_flat(rows, m, k):
    fee = T.COST / 100
    a, miss = up(rows, m)
    b, _ = up(rows, m, usdt=lambda r: r["usdt"] * k)
    c, miss2 = up(rows, m, side=lambda r: -r["side"])
    used = [r for r in rows if r["symbol"] not in miss]
    size = sum(r["usdt"] for r in used)
    tol = 1e-6 + 1e-9 * sum(r["usdt"] * (m[r["symbol"]] / r["entry"] + 1) for r in used)
    assert b == pytest.approx(a * k, rel=1e-9, abs=tol * k)
    assert miss2 == miss and a + c == pytest.approx(-2 * fee * size, rel=1e-9, abs=tol)      # 방향을 뒤집으면 비용만 두 번 남는다
    flat, _ = T.unrealized([{**r, "symbol": str(i)} for i, r in enumerate(rows)], {str(i): r["entry"] for i, r in enumerate(rows)})
    assert flat == pytest.approx(-fee * sum(r["usdt"] for r in rows), rel=1e-9, abs=1e-6)   # 시세 = 진입가 → 비용만큼만 손실
