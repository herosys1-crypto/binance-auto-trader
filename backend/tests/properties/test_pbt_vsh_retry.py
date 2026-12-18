"""Fix 568 VSH 재도전(vshr) 그림자 — 속성 시험(손절·익절 계산과 구간 상태 불변식, CLAUDE.md 규칙 6)."""
from __future__ import annotations

from hypothesis import given, strategies as st

from app.services import vsh_retry as VR

H1 = VR.H1
T0 = 20802 * 86_400_000
_px = st.floats(1e-8, 1e6, allow_nan=False, allow_infinity=False)
_any = st.floats(allow_nan=True, allow_infinity=True)


@given(_px, st.floats(-0.5, 0.6))
def test_first_levels_props(px, g):
    """① px < stop_raw 이고 손절폭 ≤ 30% 이면 반드시 값 ② 손절 = max(stop_raw, px×1.015) ③ 익절 = px − 2.5×(손절 − px)."""
    raw = px * (1 + g)
    z = VR.first_levels(px, raw)
    d_raw = (raw - px) / px
    if not (px < raw) or max(d_raw, VR.MIN_D) > VR.MAX_D_FIRST:
        assert z is None
        return
    sl, tp = z
    assert abs(sl - max(raw, px * (1 + VR.MIN_D))) <= 1e-9 * sl
    assert abs((px - tp) - 2.5 * (sl - px)) <= 1e-9 * px


@given(_px, st.floats(-0.5, 0.6))
def test_retry_levels_props(px, g):
    """손절폭 ∈ [1.5%, 15%] · 익절 < 진입 < 손절 · 손절 = px×(1+clamp)."""
    z = VR.retry_levels(px, px * (1 + g))
    assert z is not None
    sl, tp = z
    d = (sl - px) / px
    assert VR.MIN_D - 1e-9 <= d <= VR.MAX_D + 1e-9 and tp < px < sl
    assert abs(d - min(max(g, VR.MIN_D), VR.MAX_D)) < 1e-6
    assert abs((px - tp) - 2.5 * (sl - px)) <= 1e-9 * px                       # 익절 = 2.5R


@given(_any, _any)
def test_levels_never_raise(a, b):
    import math
    for f in (VR.first_levels, VR.retry_levels):
        z = f(a, b)
        if not (math.isfinite(a) and math.isfinite(b) and a > 0):
            assert z is None                                                   # 무효 입력 = None
        assert z is None or (len(z) == 2 and all(math.isfinite(x) for x in z) and z[1] < a < z[0])


_bar = st.builds(lambda o, up, dn, cr: {"o": o, "h": o * (1 + up), "l": o * (1 - dn), "c": o * (1 - dn) + o * (up + dn) * cr, "v": 1.0},
                 st.floats(0.5, 2.0), st.floats(0, 0.2), st.floats(0, 0.2), st.floats(0, 1))


@given(st.lists(_bar, min_size=0, max_size=20))
def test_retry_trigger_props(bs):
    """값이 있으면 = 종가 < 직전 3봉 저가 · 값 = 6봉 고가 × 1.005 · 7봉 미만이면 None."""
    done = [{**b, "t": T0 + k * H1} for k, b in enumerate(bs)]
    z = VR.retry_trigger(done)
    if len(done) < 7:
        assert z is None
        return
    hit = done[-1]["c"] < min(b["l"] for b in done[-4:-1])
    assert (z is not None) == hit
    if hit:
        assert z == max(b["h"] for b in done[-6:]) * 1.005


_row = st.fixed_dictionaries({"signal_ts": st.integers(0, 5).map(lambda k: T0 + k * 100 * H1), "k": st.integers(0, 50),
                              "status": st.sampled_from(["OPEN", "CLOSED"]), "roi": st.one_of(st.none(), st.floats(-60, 60)), "x": st.booleans()})


@given(st.lists(_row, max_size=8), st.integers(0, 900))
def test_plan_props(raw, dh):
    """① OPEN 있으면 open ② retry 면 최신 구간·패배·시도 < 3·now < deadline + 1시간 · deadline = 신호 + 240시간 ③ n = 그 구간 시도 수."""
    rows = [{"signal_ts": r["signal_ts"], "entry_ts": r["signal_ts"] + (1 + r["k"]) * H1, "status": r["status"],
             "roi": r["roi"] if r["status"] == "CLOSED" else None,
             "exit_t": r["signal_ts"] + (3 + r["k"]) * H1 if r["status"] == "CLOSED" and r["x"] else None} for r in raw]
    now = T0 + dh * H1
    z = VR.plan(rows, now)
    # 참조(명세 그대로) 와 양방향 일치 — free 만 내는 고장도 잡는다 (Gemini 심판)
    if any(r["status"] == "OPEN" for r in rows):
        want = {"kind": "open"}
    elif not rows:
        want = {"kind": "free"}
    else:
        sig = max(r["signal_ts"] for r in rows)
        ep = sorted((r for r in rows if r["signal_ts"] == sig), key=lambda r: r["entry_ts"])
        lt = ep[-1]
        if lt["roi"] is None or lt["exit_t"] is None or lt["roi"] > 0 or len(ep) >= 3 or now >= sig + 241 * H1:
            want = {"kind": "free"}
        else:
            want = {"kind": "retry", "signal_ts": sig, "after_t": lt["exit_t"], "deadline": sig + 240 * H1, "n": len(ep)}
    assert z == want


@given(st.lists(_bar, min_size=1, max_size=300), st.floats(0.5, 2.0), st.floats(0.015, 0.3))
def test_replay_props(hb, e, d):
    """청산가 = 손절(또는 갭 시가) · 익절(또는 갭 시가) · 기한 시가 · 그 봉이 첫 해당 봉."""
    sl, tp = e * (1 + d), e * (1 - 2.5 * d)
    hrs = [{**b, "t": T0 + k * H1} for k, b in enumerate(hb)]
    z = VR.replay(T0, e, sl, tp, hrs)
    end = T0 + VR.DAYS * 86_400_000
    if z is None:
        assert all(b["t"] < end and b["h"] < sl and b["l"] > tp for b in hrs)
        return
    k = (z["t"] - T0) // H1
    b = hrs[k]
    o = b["o"]
    assert z["px"] == {"손절": max(o, sl), "익절": min(o, tp), "기한": o}[z["why"]]
    assert all(x["t"] < end and x["h"] < sl and x["l"] > tp for x in hrs[:k])
    want = "기한" if b["t"] >= end else "손절" if b["h"] >= sl else "익절" if b["l"] <= tp else None
    assert z["why"] == want                                                   # 그 봉에서 실제로 성립 · 기한 → 손절 → 익절 순서
    assert abs(z["roi"] - ((e - z["px"]) / e * 200 - 0.4)) < 1e-9


@given(st.lists(_bar, min_size=7, max_size=12), st.integers(-3, 20), st.integers(-3, 20))
def test_retry_due_props(bs, a, dl):
    """retry_due ⇔ retry 상태 · after_t < 마지막 봉 t < deadline · retry_trigger 값 있음."""
    done = [{**b, "t": T0 + k * H1} for k, b in enumerate(bs)]
    t = done[-1]["t"]
    st_ = {"kind": "retry", "signal_ts": T0, "after_t": t + a * H1 - 10 * H1, "deadline": t + dl * H1 - 5 * H1, "n": 1}
    want = st_["after_t"] < t < st_["deadline"] and VR.retry_trigger(done) is not None
    assert VR.retry_due(done, st_) == want
    assert not VR.retry_due(done, {**st_, "kind": "free"}) and not VR.retry_due([], st_)


@given(st.lists(_bar, max_size=3), st.floats(-1, 2))
def test_replay_none_contract(hb, e):
    """빈 목록 · 시작 시각 불일치 · 진입 ≤ 0 = None."""
    hrs = [{**b, "t": T0 + H1 + k * H1} for k, b in enumerate(hb)]          # 시작이 T0 아님
    assert VR.replay(T0, 1.0, 1.1, 0.75, hrs) is None
    assert VR.replay(T0, 1.0, 1.1, 0.75, []) is None
    if e <= 0:
        assert VR.replay(T0, e, 1.1, 0.75, [{**hb[0], "t": T0}] if hb else []) is None
