"""Fix 515 속성 — 장기 하락 뒤 급등 초입 LONG 일봉 판정."""
from __future__ import annotations

from hypothesis import given, settings, strategies as st

from app.services import prepump_long as P
from app.services.pump_flip import roi_pct

D1 = P.D1
T0 = 1_780_000_000_000 // D1 * D1
px = st.floats(min_value=1e-5, max_value=1e4, allow_nan=False, allow_infinity=False)


@st.composite
def series(draw, n_min=125, n_max=170):
    n = draw(st.integers(n_min, n_max))
    start = draw(px)
    rs = draw(st.lists(st.floats(0.7, 1.4, allow_nan=False), min_size=n, max_size=n))
    qvs = draw(st.lists(st.floats(0.0, 1e6, allow_nan=False), min_size=n, max_size=n))
    out, c = [], start
    for k, (r, q) in enumerate(zip(rs, qvs)):
        o, c = c, max(1e-8, c * r)
        out.append({"t": T0 + k * D1, "o": o, "h": max(o, c) * 1.02, "l": min(o, c) * 0.98, "c": c, "qv": q})
    return out


def _ref_signal(bars, i, p):
    """독립 기준(연구 스크립트 정의를 그대로 다시 씀)."""
    j = i - 1
    if j < 120:
        return False
    hi = max(b["h"] for b in bars[j - 119:j + 1])
    dd = 1 - bars[j]["c"] / hi
    v20 = sum(b["qv"] for b in bars[j - 19:j + 1]) / 20
    v90 = sum(b["qv"] for b in bars[j - 89:j + 1]) / 90
    base = dd >= p.dd_main or (dd >= p.dd_dry and v90 > 0 and v20 <= p.dry_ratio * v90)
    avg = sum(b["qv"] for b in bars[i - 20:i]) / 20
    trig = bars[i]["c"] > bars[i]["o"] and avg > 0 and bars[i]["qv"] >= p.vol_mult * avg
    return base and trig


@settings(max_examples=150, deadline=None)
@given(series(), st.data())
def test_signal_matches_reference_and_no_lookahead(bars, data):
    p = P.Params()
    i = data.draw(st.integers(121, len(bars) - 1))
    s = P.signal_at(bars, i, p)
    assert (s is not None) == _ref_signal(bars, i, p)
    future = [dict(b, c=b["c"] * 3, h=b["h"] * 3, qv=b["qv"] * 7) for b in bars[i + 1:]]
    s2 = P.signal_at(bars[:i + 1] + future, i, p)
    assert s == s2                                               # i 뒤 봉을 바꿔도 같음
    if s:
        assert s["sl"] < s["price"] < s["tp"]


@given(px, st.floats(0.03, 0.5), st.floats(0.05, 3.0), st.lists(st.tuples(px, px, px, px), min_size=1, max_size=40))
def test_exit_reason_consistent(entry, slp, tpp, raw):
    sl, tp = entry * (1 - slp), entry * (1 + tpp)
    bars = []
    for k, (a, b, c, d) in enumerate(raw):
        o, cl = a, d
        bars.append({"t": T0 + k * D1, "o": o, "h": max(a, b, c, d), "l": min(a, b, c, d), "c": cl})
    r = P.walk_exit(entry, sl, tp, bars, 30)
    if r is None:
        assert len(bars) < 30
        return
    price, why, t = r
    b = next(x for x in bars if x["t"] == t)
    roi = roi_pct("LONG", entry, price, 2)                       # 운영 ROI(왕복비용 포함)와 사유가 맞는다 (Gemini 심판)
    if why == "손절":
        assert price <= sl and b["l"] <= sl and roi < 0
    elif why == "익절":
        assert price == tp and b["l"] > sl and roi > 0
    else:
        assert why == "기한" and price == b["c"] and t == bars[29]["t"]
    for x in bars:                                               # 청산 봉 전에는 아무 조건도 닿지 않았다
        if x["t"] >= t:
            break
        assert x["l"] > sl and x["h"] < tp


@given(st.dictionaries(st.sampled_from(["dd_main", "dd_dry", "vol_mult", "sl", "tp", "hold_days", "cooldown_days", "zz"]),
                       st.one_of(st.floats(allow_nan=True), st.text(max_size=3), st.integers(-5, 500))))
def test_params_always_in_bounds(d):
    p = P.Params.from_dict(d)
    for k, (lo, hi) in P.Params.BOUNDS.items():
        assert lo <= getattr(p, k) <= hi


@st.composite
def crash_then_pump(draw):
    """신호가 실제로 나는 모양: 120일 안 고점 → dd 만큼 하락 → 마지막 봉 양봉·거래대금 mult 배 (Gemini 심판: 생성기가 신호를 못 만들면 공허)."""
    n = draw(st.integers(125, 170))
    hi = draw(px)
    dd = draw(st.floats(0.55, 0.97))
    mult = draw(st.floats(1.0, 12.0))
    noise = draw(st.lists(st.floats(0.97, 1.03), min_size=n, max_size=n))
    qv = draw(st.floats(1.0, 1e6))
    pk = draw(st.integers(n - 115, n - 30))                     # 고점 위치(전날 기준 120봉 안)
    out = []
    for k in range(n):
        lvl = hi if k == pk else hi * (1 - dd) * noise[k]
        out.append({"t": T0 + k * D1, "o": lvl, "h": hi if k == pk else lvl * 1.005, "l": lvl * 0.995, "c": lvl, "qv": qv})
    last = out[-1]
    up = draw(st.floats(1.001, 1.3))
    last.update(c=last["o"] * up, h=last["o"] * up * 1.01, qv=qv * mult)
    return out, dd, mult


@settings(max_examples=200, deadline=None)
@given(crash_then_pump())
def test_signal_invariants_on_real_shapes(case):
    bars, dd, mult = case
    p = P.Params()
    i = len(bars) - 1
    s = P.signal_at(bars, i, p)
    assert (s is not None) == _ref_signal(bars, i, p)
    if dd >= 0.82 and mult >= 5.5:                              # 여유를 둔 확실한 경우 → 반드시 신호 (불변식이 실제로 돈다)
        assert s is not None
    if s:
        assert s["sl"] < s["price"] < s["tp"] and s["base"] in ("dd80", "dd70dry") and s["mult"] >= p.vol_mult
        assert s == P.signal_at(bars[:i + 1] + [dict(bars[-1], t=bars[-1]["t"] + D1, c=1e9)], i, p)
