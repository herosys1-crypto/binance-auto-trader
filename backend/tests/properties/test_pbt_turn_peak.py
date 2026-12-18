"""Fix 569 급등 꺾임 SHORT — 속성 시험(Hypothesis). 불변식:
  levels : 결과가 있으면 px < sl · d ∈ [1.5%, 40%] · sl = px(1+d) · 없으면 입력이 범위 밖 · 예외 없음
  replay : 끝나면 그 봉 = 처음으로 기한·손절이 걸린 봉 · 손절 가격 ≤ 첫 손절(잠금은 내려가기만) · 손절 체결가 ≥ 그 봉 시가 · roi 공식 일치
  limit_fill : 체결가 ≥ 지정가 · 체결 봉 고가 ≥ 지정가 · 체결 봉 앞 봉들은 지정가 미만 · 예외 없음
"""
from __future__ import annotations

import math

from hypothesis import given, strategies as st

from app.services import turn_peak as T

H1, H4 = T.H1, T.H4
fin = st.floats(min_value=1e-6, max_value=1e6, allow_nan=False, allow_infinity=False)
anyf = st.floats(allow_nan=True, allow_infinity=True)


@given(anyf, anyf)
def test_levels_never_raise_and_bounds(px, stop):
    z = T.levels(px, stop)
    ok = math.isfinite(px) and math.isfinite(stop) and 0 < px < stop and max((stop - px) / px, T.MIN_D) <= T.MAX_D \
        and math.isfinite(px * (1 + max((stop - px) / px, T.MIN_D)))
    assert (z is not None) == ok                                         # 양방향 — 늘 None 인 구현은 못 지나간다
    if z is None:
        return
    sl, d = z
    assert 0 < px < sl and T.MIN_D <= d <= T.MAX_D and math.isclose(sl, px * (1 + d), rel_tol=1e-12)
    assert px < stop and (d == T.MIN_D or math.isclose(d, (stop - px) / px, rel_tol=1e-12))


bar = st.tuples(st.floats(0.5, 1.5), st.floats(0.0, 0.3), st.floats(0.0, 0.3))   # 시가 · 위꼬리 · 아래꼬리


def _hours(raw, t0=0):
    return [{"t": t0 + k * H1, "o": o, "h": o * (1 + u), "l": o * (1 - dn), "c": o} for k, (o, u, dn) in enumerate(raw)]


@given(st.lists(bar, min_size=1, max_size=300), st.floats(0.02, 0.4), st.booleans())
def test_replay_first_hit_and_lock_only_down(raw, d, lim):
    e = 1.0
    sl = e * (1 + d)
    hrs = _hours(raw)
    z = T.replay(0, e, sl, d, hrs, lim)
    # 참조 구현
    cur, ref = sl, None
    for n, x in enumerate(hrs):
        if x["t"] >= T.DAYS * 86_400_000:
            ref = ("기한", x["o"], x["t"]); break
        if x["h"] >= cur:
            ref = ("손절", max(x["o"], cur), x["t"]); break
        if not (lim and n == 0):
            m = math.floor((1 - x["l"] / e) / d)
            if m >= 2:
                cur = min(cur, e * (1 - (m - 1) * d))
        assert cur <= sl
    if ref is None:
        assert z is None
        return
    assert (z["why"], z["px"], z["t"]) == ref and math.isclose(z["roi"], (e - z["px"]) / e * 200 - 0.4, abs_tol=1e-9)
    if z["why"] == "손절":
        assert z["px"] <= max(sl, hrs[[h["t"] for h in hrs].index(z["t"])]["o"])


@given(st.lists(bar, min_size=0, max_size=600), st.floats(0.5, 1.5), st.floats(0.01, 0.6), st.sampled_from(["tpk7", "tpkB"]),
       st.integers(0, 800))
def test_limit_fill_contract(raw, close, up, kind, k_now):
    sig = {"signal_ts": 0, "close": close, "stop": close * (1 + up)}
    hrs = _hours(raw, H4)
    now = H4 + k_now * H1
    z = T.limit_fill(kind, sig, hrs, now)
    assert z["state"] in ("fill", "wait", "expired", "none")
    if kind == "tpk7" and z["state"] in ("wait", "expired"):            # 안 체결 = 창 안 모든 봉이 지정가 미만
        lim = close * 1.07
        assert lim < sig["stop"] and all(h["h"] < lim for h in hrs if H4 <= h["t"] < H4 + T.WIN4 * H4)
        if z["state"] == "expired":
            assert now >= H4 + T.WIN4 * H4 and hrs and hrs[-1]["t"] + H1 >= H4 + T.WIN4 * H4
    if kind == "tpkB":                                                    # 참조 구현과 같은 결과
        assert z == _ref_b(sig, hrs, now)
    if z["state"] != "fill":
        return
    j = [h["t"] for h in hrs].index(z["t"])
    assert hrs[j]["o"] <= z["px"] <= hrs[j]["h"]                       # 체결가 = max(시가, 지정가) 는 그 봉 안
    if kind == "tpk7":
        lim = close * 1.07
        assert z["px"] == max(hrs[j]["o"], lim) and all(h["h"] < lim for h in hrs[:j]) and z["t"] < H4 + T.WIN4 * H4
    else:
        assert z["t"] >= H4 + H4                                          # 급락 4시간봉이 마감한 뒤에만


def _ref_b(sig, hrs, now):
    close, stop, t0 = sig["close"], sig["stop"], H4
    if not close < stop:
        return {"state": "none"}
    fours = []
    for k in range(0, len(hrs) - 3):
        t = hrs[k]["t"]
        if t % H4 == 0 and hrs[k + 3]["t"] == t + 3 * H1:
            fours.append((t, hrs[k + 3]["c"]))
    hit = next(((t, c) for t, c in fours if t0 <= t < t0 + T.WIN4 * H4 and c <= close * 0.8), None)
    if hit is None:
        return {"state": "expired"} if now >= t0 + T.WIN4 * H4 and hrs and hrs[-1]["t"] + H1 >= t0 + T.WIN4 * H4 else {"state": "wait"}
    lim, start = hit[1] * 1.1, hit[0] + H4
    end = start + T.WIN4 * H4
    if not lim < stop:
        return {"state": "none"}
    for h in hrs:
        if start <= h["t"] < end and h["h"] >= lim:
            return {"state": "fill", "t": h["t"], "px": max(h["o"], lim)}
    return {"state": "expired"} if now >= end and hrs and hrs[-1]["t"] + H1 >= end else {"state": "wait"}


@given(st.lists(st.fixed_dictionaries({"o": anyf, "h": anyf, "l": anyf, "c": anyf, "v": anyf}), min_size=0, max_size=80))
def test_signals_never_raise(rows):
    bars = [{"t": k * H4, **r} for k, r in enumerate(rows)]
    assert isinstance(T.signals(bars), dict)
