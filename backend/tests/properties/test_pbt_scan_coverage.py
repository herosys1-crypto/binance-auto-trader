"""Fix 564 속성 — 누락 감사 판정.

 C1 미래 무관: 뒤에 봉을 더 붙여도 이미 있던 봉의 신호는 같다(1번 워커가 그 봉 마감 때 본 입력만 쓴다).
 C2 구간 분해: [a, b] 신호 = 봉마다 따로 본 신호의 합.
 C3 분류: seen ⇔ 그 종목·그 봉이 기록에 있음 · 다른 종목 기록은 분류를 바꾸지 않는다.
"""
from hypothesis import given, settings, strategies as st

from app.services import pump_flip as PF
from app.services import scan_coverage as C

H4 = C.H4
T0 = 20800 * 86_400_000
P = PF.Params()


@st.composite
def _series(draw):
    n = draw(st.integers(60, 260))
    p, out = 1.0, []
    pump_at = draw(st.integers(0, n))
    for k in range(n):
        if pump_at <= k < pump_at + 14:
            r = draw(st.floats(1.03, 1.12))
        else:
            r = draw(st.floats(0.97, 1.03))
        o, c = p, p * r
        if k == pump_at + 14:
            c = p * draw(st.floats(0.85, 0.99))
        out.append({"t": T0 + k * H4, "o": o, "h": max(o, c) * draw(st.floats(1.0, 1.03)), "l": min(o, c) * draw(st.floats(0.97, 1.0)), "c": c})
        p = c
    return out


@settings(max_examples=150, deadline=None)
@given(_series(), st.integers(1, 30))
def test_no_lookahead_and_split(bars, extra):
    lo, hi = bars[0]["t"], bars[-1]["t"]
    base = C.pf_signal_times(bars, P, lo, hi)
    more = bars + [{**bars[-1], "t": bars[-1]["t"] + (k + 1) * H4} for k in range(extra)]
    assert C.pf_signal_times(more, P, lo, hi) == base                        # C1
    singles = [t for b in bars for t in C.pf_signal_times(bars, P, b["t"], b["t"])]
    assert singles == base                                                   # C2


@settings(max_examples=300, deadline=None)
@given(st.dictionaries(st.sampled_from(["A", "B", "C"]), st.lists(st.integers(0, 60), max_size=5), max_size=3),
       st.sampled_from(["A", "B", "C"]), st.integers(0, 60), st.lists(st.integers(0, 60), max_size=5))
def test_classify_seen_iff_recorded(rec_bars, sym, k, other):
    rec = {s: [T0 + x * H4 for x in v] for s, v in rec_bars.items()}
    t = T0 + k * H4
    kind = C.classify(sym, t, rec, P)
    assert (kind == "seen") == (t in rec.get(sym, []))                      # C3
    rec2 = {**rec, "ZZZ": [T0 + x * H4 for x in other]}
    assert C.classify(sym, t, rec2, P) == kind


_state = st.one_of(st.none(), st.fixed_dictionaries({
    "mode": st.one_of(st.sampled_from(["IDLE", "WATCH", "SHORT", "LONG"]), st.text(max_size=8), st.none()),
    "sig_t": st.one_of(st.none(), st.integers(0, 120).map(lambda x: T0 + x * H4)),
    "last_sig_t": st.one_of(st.none(), st.integers(0, 120).map(lambda x: T0 + x * H4)),
    "last4": st.integers(0, 120).map(lambda x: T0 + x * H4)}))
_rec = st.dictionaries(st.sampled_from(["A", "B"]), st.lists(st.integers(0, 120).map(lambda x: T0 + x * H4), max_size=4), max_size=2)


@settings(max_examples=500, deadline=None)
@given(_rec, st.sampled_from(["A", "B"]), st.integers(0, 120), _state, st.booleans(), st.booleans(), st.booleans(),
       st.lists(st.integers(0, 120).map(lambda x: T0 + x * H4), max_size=3))
def test_classify_full_space(rec, sym, k, state, watched, realtime, busy, extra):
    """C4 모든 입력(상태·무장·실시간·보유)에서:
      ① seen ⇔ 기록 있음 ② 기록 없고 busy → cooldown ③ pending 은 실시간·무장일 때만
      ④ 하루 감사(realtime=False)는 상태·무장과 무관 ⑤ 기록을 더하면 missed 가 될 수는 없다(단조)."""
    t = T0 + k * H4
    kind = C.classify(sym, t, rec, P, state, watched, realtime, busy)
    assert kind in ("seen", "cooldown", "pending", "missed")
    assert (kind == "seen") == (t in rec.get(sym, []))
    if kind != "seen" and busy:
        assert kind == "cooldown"
    if kind == "pending":
        assert realtime and watched
    if not realtime:
        assert kind == C.classify(sym, t, rec, P, None, False, False, busy)
    more = {**rec, sym: rec.get(sym, []) + extra}
    after = C.classify(sym, t, more, P, state, watched, realtime, busy)
    if kind != "missed":
        assert after != "missed"
