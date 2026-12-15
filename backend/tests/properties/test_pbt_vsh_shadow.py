"""Fix 561 1시간봉 거래량 ×30 윗꼬리 SHORT 그림자 청산 재생 — 속성 시험(손익 계산 불변식, CLAUDE.md 규칙 6)."""
from __future__ import annotations

from hypothesis import given, settings, strategies as st

from app.services import vsh as V
from app.services import vsw

H1 = V.H1
T0 = 20802 * 86_400_000


_hb = st.builds(lambda o, up, dn: {"o": o, "h": o * (1 + up), "l": o * (1 - dn), "c": o},
                st.floats(0.5, 2.0), st.floats(0, 0.3), st.floats(0, 0.3))


@settings(max_examples=300, deadline=None)
@given(st.sampled_from(V.MODES), st.lists(_hb, max_size=300), st.floats(0.5, 2.0), st.floats(0.01, 0.5))
def test_replay_props(mode, hb, e, gap):
    """불변식: ① 청산가 = 손절(또는 갭 시가) · 갈래 익절가(또는 갭 시가) · 기한 시가 ② roi 식 ③ 닫힌 봉 뒤 봉은 결과를 안 바꿈 ④ 익절 이익 ≥ 갈래 익절폭."""
    sl, tpk = e * (1 + gap), 1 - V.ARMS[mode]["tp"]
    hrs = [{**b, "t": T0 + k * H1} for k, b in enumerate(hb)]
    z = V.replay(mode, T0, e, sl, hrs)
    if z is None:
        assert len(hrs) <= 240 and all(b["h"] < sl and b["l"] > e * tpk for b in hrs)
        return
    k = (z["t"] - T0) // H1
    o = hrs[k]["o"]
    assert z["px"] == {"손절": max(o, sl), "익절": min(o, e * tpk), "기한": o}[z["why"]]
    assert abs(z["roi"] - ((e - z["px"]) / e * 200 - 0.4)) < 1e-9
    assert V.replay(mode, T0, e, sl, hrs[:k + 1]) == z
    if z["why"] == "익절":
        assert z["roi"] >= V.ARMS[mode]["tp"] * 200 - 0.4 - 1e-9


_bar = st.builds(lambda o, up, dn, ch, v: {"o": o, "h": max(o, o * (1 + ch)) * (1 + up), "l": min(o, o * (1 + ch)) * (1 - dn), "c": o * (1 + ch), "v": v},
                 st.floats(0.5, 2.0), st.floats(0, 0.6), st.floats(0, 0.3), st.floats(-0.3, 0.3), st.floats(1, 1e6))


def _edges(bars, i):
    """조건 네 개의 비(값/문턱) — 1 이상이면 통과. 독립 계산(statistics)."""
    import statistics as S
    b = bars[i]
    w = [x["c"] for x in bars[i - 19:i + 1]]
    return ((b["v"] / (30 * S.median(x["v"] for x in bars[i - 30:i]))), b["h"] / ((S.fmean(w) + 2 * S.pstdev(w)) * 1.04),
            (b["h"] / max(b["o"], b["c"]) - 1) / 0.04, vsw.rsi6([x["c"] for x in bars])[i] / 70)


def _near(e):
    return any(abs(x - 1) < 1e-9 for x in e)


_flatbar = st.builds(lambda o, v: {"o": o, "h": o * 1.005, "l": o * 0.995, "c": o, "v": v}, st.floats(0.98, 1.02), st.floats(50, 150))
_hist = st.one_of(st.lists(_bar, min_size=41, max_size=90), st.lists(_flatbar, min_size=41, max_size=90))
_last = st.one_of(st.none(), st.builds(lambda vm, hi, cl: {"o": 1.0, "h": hi, "l": 0.99, "c": cl, "v": vm * 100},
                                       st.floats(20, 45), st.floats(1.0, 1.6), st.floats(0.95, 1.3)))
SEEN = {"sig": 0, "n": 0}


@settings(max_examples=400, deadline=None)
@given(_hist, _last, st.floats(0.01, 100), st.floats(0.01, 100))
def test_signal_props(bars, last, kp, kv):
    """불변식: ① 독립 계산과 같다 ② 가격·거래량 단위를 바꿔도 같다 ③ ×30 신호면 Fix 560 ×15 식도 신호 ④ 맨 끝 봉 거래량 0 이면 신호 없음.
    (부동소수 경계 = 어느 비가 1 에서 1e-9 안이면 ①② 건너뜀)"""
    if last is not None:                                                       # 문턱 근처 급등 봉(거래량 ×20~45 · 윗꼬리)
        bars = bars[:-1] + [{**last, "h": max(last["h"], last["c"], 1.0)}]
    bars = [{**b, "t": T0 + k * H1} for k, b in enumerate(bars)]
    i = len(bars) - 1
    got = bool(V.last_bar_signals(bars))
    SEEN["n"] += 1
    SEEN["sig"] += got
    e = _edges(bars, i)
    if not _near(e):
        assert got == all(x >= 1 for x in e)
    scaled = [{**b, **{q: b[q] * kp for q in "ohlc"}, "v": b["v"] * kv} for b in bars]
    if not _near(e) and not _near(_edges(scaled, i)):
        assert bool(V.last_bar_signals(scaled)) == got
    if got:
        assert vsw.is_signal(bars, i, vsw.rsi6([x["c"] for x in bars]))
    assert not V.last_bar_signals(bars[:-1] + [{**bars[-1], "v": 0.0}])


def test_signal_props_generator_hits_signals():
    """위 속성 시험이 신호가 실제로 나는 경우도 충분히 밟는지(헛돌지 않는지)."""
    SEEN.update(sig=0, n=0)
    test_signal_props()
    assert SEEN["n"] >= 100 and SEEN["sig"] >= 10, SEEN
