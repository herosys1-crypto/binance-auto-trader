"""Fix 603 분산 묶음 — 주문 만들기의 불변식 (services/bundle_live.py 머리글 1~6)."""
from decimal import Decimal as D

from hypothesis import given, strategies as st

from app.services import bundle_live as V

SYM = ["AUSDT", "BUSDT", "CUSDT", "DUSDT", "EUSDT"]
rule = st.builds(lambda k, mn, mx, n: {"step": D(1).scaleb(-k), "min_qty": D(1).scaleb(-k) * mn, "max_qty": D(mx), "min_notional": D(n)},
                 st.integers(0, 4), st.integers(1, 5), st.sampled_from([100, 5000, 10 ** 7]), st.sampled_from([5, 20, 100]))


@st.composite
def case(draw):
    rules = {s: draw(rule) for s in SYM}
    px = {s: draw(st.floats(0.001, 90000, allow_nan=False)) for s in SYM}
    w = draw(st.dictionaries(st.sampled_from(SYM), st.floats(-1.5, 1.5, allow_nan=False), max_size=5))
    held = {}
    for s in SYM:
        for d in ("LONG", "SHORT"):
            usd = draw(st.sampled_from([0, 0, 1, 7, 90, 3000]))
            q = V.floor_step(D(usd) / D(str(px[s])), rules[s]["step"])
            if q > 0:
                held[(s, d)] = q
    return w, held, px, rules, draw(st.floats(0, 200000)), draw(st.floats(0.1, 3))


def after(held, orders):
    q = dict(held)
    for o in orders:
        k = (o["symbol"], o["side"])
        q[k] = q.get(k, D(0)) + (o["qty"] if o["action"] == "OPEN" else -o["qty"])
        assert q[k] >= 0, "묶음 몫보다 많이 닫음"
    return q


def both(w, held, px, rules, base, mult):
    """워커처럼: 줄이기 → 남은 것으로 늘리기."""
    a, _ = V.make_orders(w, held, px, rules, base, mult, "CLOSE")
    assert all(o["action"] == "CLOSE" for o in a)
    b, _ = V.make_orders(w, {k: v for k, v in after(held, a).items() if v > 0}, px, rules, base, mult, "OPEN")
    assert all(o["action"] == "OPEN" for o in b)
    return a + b


@given(case(), st.sets(st.sampled_from(SYM)))
def test_닫기가_실패해도_총노출과_방향을_지킨다(c, failed):
    w, held, px, rules, base, mult = c
    a, _ = V.make_orders(w, held, px, rules, base, mult, "CLOSE")
    mid = {k: v for k, v in after(held, [o for o in a if o["symbol"] not in failed]).items() if v > 0}
    b, _ = V.make_orders(w, mid, px, rules, base, mult, "OPEN")
    end = after(mid, b)
    g = lambda q: sum(float(v) * px[s] for (s, _d), v in q.items())      # noqa: E731
    assert g(end) <= max(g(mid), V.MAX_GROSS * mult * base) * (1 + 1e-9) + 1e-6
    for o in b:
        assert mid.get((o["symbol"], "SHORT" if o["side"] == "LONG" else "LONG"), D(0)) == 0


@given(case())
def test_주문_불변식(c):
    w, held, px, rules, base, mult = c
    orders = both(w, held, px, rules, base, mult)
    q = after(held, orders)
    g = sum(abs(x) for x in w.values())
    k = mult * min(1.0, V.MAX_GROSS / g if g else 1.0)
    big = {(o["symbol"], o["side"]) for o in orders if o["qty"] >= V.floor_step(rules[o["symbol"]]["max_qty"], rules[o["symbol"]]["step"])}
    kinds = [o["action"] for o in orders]
    assert kinds == sorted(kinds)                                                       # 닫기 먼저
    for o in orders:
        r = rules[o["symbol"]]
        assert 0 < o["qty"] <= r["max_qty"] and o["qty"] % r["step"] == 0
        if o["action"] == "OPEN":
            assert o["qty"] * D(str(px[o["symbol"]])) >= r["min_notional"] and o["qty"] >= r["min_qty"]
    opened = 0.0
    for s in SYM:
        x, P = w.get(s, 0.0), D(str(px[s]))
        L, S = q.get((s, "LONG"), D(0)), q.get((s, "SHORT"), D(0))
        want = "LONG" if x > 0 else "SHORT" if x < 0 else None
        if not any(b[0] == s for b in big):
            assert (L if want != "LONG" else 0) == 0 and (S if want != "SHORT" else 0) == 0          # 한 방향만 · 목표 0 = 남김없이
        if want and any(o["symbol"] == s and o["action"] == "OPEN" for o in orders):
            assert float(q[(s, want)] * P) <= abs(x) * k * base * (1 + 1e-6) + 1e-6                    # 목표를 넘겨 사지 않는다
            opened += float(q[(s, want)] * P)
    assert opened <= V.MAX_GROSS * mult * base * (1 + 1e-6) + 1e-6


@given(case())
def test_다시_부르면_더_할_일이_없다(c):
    w, held, px, rules, base, mult = c
    one = both(w, held, px, rules, base, mult)
    if any(o["qty"] >= V.floor_step(rules[o["symbol"]]["max_qty"], rules[o["symbol"]]["step"]) for o in one):
        return                                                                             # 한 번에 못 내는 큰 주문은 여러 날에 걸친다
    if len(both(w, {}, px, rules, base, mult)) and sum(abs(x) for x in w.values()) >= V.MAX_GROSS * 0.99:
        return                                                                             # 상한에 걸려 잘린 것은 다음 날 다시 맞춘다
    two = both(w, {k: v for k, v in after(held, one).items() if v > 0}, px, rules, base, mult)
    assert not two


@given(case())
def test_정리는_모두_닫는다(c):
    _, held, px, rules, *_ = c
    orders, skip = V.make_orders({}, held, px, rules, 0.0, 1.0, "CLOSE")
    q = after(held, orders)
    assert not skip and all(o["action"] == "CLOSE" for o in orders)
    for (s, d), v in q.items():
        assert v == 0 or held[(s, d)] > 19 * rules[s]["max_qty"]


@given(st.floats(-1e6, 1e9, allow_nan=False), st.floats(0, 1e7, allow_nan=False))
def test_기준_금액(m, c):
    b = V.base_equity(m, c)
    assert 0 <= b <= max(0, c) and b <= max(0, m)


@given(case(), st.dictionaries(st.sampled_from(SYM), st.sampled_from([None, 0.0, float("nan"), float("inf"), -1.0]), min_size=1))
def test_가격이_이상해도_총노출을_지킨다(c, broken):
    w, held, px, rules, base, mult = c
    seen = {s: p for s, p in {**px, **broken}.items() if p is not None}
    a, _ = V.make_orders(w, held, seen, rules, base, mult, "CLOSE")
    mid = {k: v for k, v in after(held, a).items() if v > 0}
    b, _ = V.make_orders(w, mid, seen, rules, base, mult, "OPEN")
    assert not {o["symbol"] for o in a + b} & set(broken)
    if any(s in broken for s, _d in mid):
        assert b == []
    g = sum(float(v) * px[s] for (s, _d), v in after(mid, b).items())
    assert g <= max(sum(float(v) * px[s] for (s, _d), v in mid.items()), V.MAX_GROSS * mult * base) * (1 + 1e-9) + 1e-6


@given(st.fixed_dictionaries({k: st.one_of(st.none(), st.sampled_from(["", " ", "0", "-1", "nan", "inf", "1e99", "abc", "on", "off", "2", "2.5", "300", "1000"]), st.text(max_size=6)) for k in V.SETTINGS}))
def test_설정이_모두_정상일_때만_준비된다(raw):
    import unittest.mock as m
    with m.patch("app.services.system_settings_service.SystemSettingsService.get", lambda self, k, default=None: raw[k]):
        p = V.params(None)
    if p["ready"]:
        assert p["mode"] in ("off", "shadow", "on") and p["account_id"] >= 1 and 300 <= p["capital"] <= 1e7 and 1 <= p["loss"] <= p["capital"] and 0.1 <= p["mult"] <= 3
    if raw[V.S_MODE] is not None and not raw[V.S_MODE].strip():
        assert not p["ready"] and p["mode"] == ""
