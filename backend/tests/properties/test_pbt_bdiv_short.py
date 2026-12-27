"""Fix 587 가상 2단계 SHORT 판정 불변식 (Hypothesis) — 측정 코드(2026-12-21 sim2·bt.follow)를 그대로 옮긴 기준과 같은가.

S1 진행: advance(open_pos(진입 봉), 경로) 의 결과(사유·손익·2단계·봉 수) = 측정 run() 과 같다. 측정이 「아직 열림」이면 포지션도 열려 있다.
S2 나눠 진행: 경로를 아무 데서나 나눠 여러 회차로 진행해도 한 번에 진행한 것과 같다(회차 경계에 무관 · 멱등).
S3 손익 경계: 익절이면 손익 = 총 포지션 × (0.25 − 비용률) > 0 · 손절이면 < 0 · 어떤 경우도 손실 ≤ 총 증거금.
S4 진입: find_entry = 측정 follow() — 신호 마감 뒤 유효 시간 안 첫 봉에서 고가 ≥ (직전 20봉 BB 상단 × 1.15), 진입가 = max(그 값, 시가).
"""
import math
import statistics

import pytest

hyp = pytest.importorskip("hypothesis")
from hypothesis import assume, example, given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from app.services import bdiv as D  # noqa: E402
from app.services import bdiv_short as S  # noqa: E402

M15 = S.M15
SP = S.SP()


def ref_run(e, path, tp=25, sl=45, hold_bars=672, LEV=2, M1=1000, M2=2000, FEE=0.0018):
    """측정 sim2.run (유효 시간 거르기만 뺌) — 글자 그대로."""
    p = e; legs = [(M1 * LEV, p)]; st2 = p * 1.30
    for k, (h, l, c) in enumerate(path):
        if len(legs) == 1 and h >= st2: legs.append((M2 * LEV, st2))
        notional = sum(n for n, _ in legs); qty = sum(n / px for n, px in legs); avg = notional / qty
        liq = avg * (1 + 1 / LEV * 0.97)
        if sl and h >= p * (1 + sl / 100): x = p * (1 + sl / 100); why = "손절"
        elif h >= liq: x = liq; why = "청산"
        elif k > 0 and l <= avg * (1 - tp / 100): x = avg * (1 - tp / 100); why = "익절"
        elif k >= hold_bars: x = c; why = "기한"
        else: continue
        pnl = sum(n * (px - x) / px for n, px in legs) - notional * FEE
        return dict(pnl=pnl, why=why, stage2=len(legs) == 2, bars=k)
    return None


@st.composite
def paths(draw, n_max=120):
    """진입가 100 부근에서 시작하는 15분봉 경로(봉마다 ±12% 안 움직임) — 2단계·손절·익절이 고루 나오게."""
    n = draw(st.integers(1, n_max))
    steps = draw(st.lists(st.floats(-0.12, 0.12, allow_nan=False), min_size=n, max_size=n))
    wick = draw(st.lists(st.tuples(st.floats(0, 0.08), st.floats(0, 0.08)), min_size=n, max_size=n))
    out, px, t = [], 100.0, 10 * M15
    for d, (a, b) in zip(steps, wick):
        o = px; c = max(1e-3, px * (1 + d))
        out.append({"t": t, "o": o, "h": max(o, c) * (1 + a), "l": min(o, c) * (1 - b), "c": c, "v": 1.0})
        px, t = c, t + M15
    if draw(st.booleans()):                                           # 진입 봉 저가가 깊은 경우(진입 전 저가 — 익절로 쓰면 안 됨)
        out[0]["l"] = out[0]["l"] * 0.5
    e = draw(st.floats(min_value=out[0]["l"], max_value=out[0]["h"]))
    return out, e


def _close(a, b):
    return abs(a - b) <= 1e-6 * max(1.0, abs(b))


@settings(max_examples=400, deadline=None)
@given(paths(), st.sampled_from([45, 0]))
def test_s1_advance_equals_measurement(pe, sl):
    bars, e = pe
    sp = S.SP(hold_bars=60, sl_pct=sl)                                # sl 0 = 손절 없음 → 청산(가정) 갈래도 본다
    p0 = S.open_pos("X", 0, bars[0], e, sp)
    p0.pop("sp")                                                      # 측정 비교용 설정(손절 0)은 저장 설정 검사를 거치지 않게 직접 준다
    pos, closed = S.advance(p0, bars, sp)
    ref = ref_run(e, [[b["h"], b["l"], b["c"]] for b in bars], sl=sl, hold_bars=60)
    if ref is None:
        assert closed is None and pos is not None and pos["last_t"] == bars[-1]["t"]
    else:
        assert pos is None and closed["why"] == ref["why"] and closed["stage2"] == ref["stage2"] and closed["bars"] == ref["bars"]
        assert _close(closed["pnl"], round(ref["pnl"], 2))


@settings(max_examples=300, deadline=None)
@given(paths(), st.lists(st.integers(0, 120), max_size=6))
def test_s2_chunked_equals_whole(pe, cuts):
    bars, e = pe
    sp = S.SP(hold_bars=60)
    whole = S.advance(S.open_pos("X", 0, bars[0], e, sp), bars, sp)
    pos, closed = S.open_pos("X", 0, bars[0], e, sp), None
    edges = sorted({c for c in cuts if c < len(bars)} | {len(bars)})
    lo = 0
    for hi in edges:
        if closed:
            break
        pos, closed = S.advance(pos, bars[lo:hi], sp)
        pos2, closed2 = S.advance(pos, bars[lo:hi], sp) if pos else (pos, None)   # 같은 봉을 다시 줘도 그대로
        assert closed2 is None and pos2 == pos
        lo = hi
    assert (closed or None) == whole[1] and (pos if not closed else None) == whole[0]


@st.composite
def valid_sps(draw):
    lev = draw(st.integers(1, 5))
    room = 97 / lev                                                   # 2단계 자리는 1단계 청산 자리(%) 아래에서 고르게 뽑는다(레버 4·5 도 나오게)
    add = draw(st.floats(1, min(200, room - 0.01)))
    sp = S.SP(m1=draw(st.floats(1, 100_000)), m2=draw(st.floats(1, 100_000)), lev=lev, add_pct=add,
              tp_pct=draw(st.floats(1, 90)), sl_pct=draw(st.floats(add + 0.01, 500)), hold_bars=draw(st.sampled_from([1, 2, 5, 30, 90, 960])),
              cost=draw(st.sampled_from([0.0, 0.0018, 0.004, 0.01, 0.03, 0.045])))
    assume(S.valid(sp))
    return sp


@settings(max_examples=400, deadline=None)
@given(paths(), valid_sps())
@example(([{"t": 10 * M15, "o": 99.5, "h": 99.5, "l": 99.5, "c": 99.5, "v": 1.0},      # 반올림 전 0.015 — 반 센트 경계(코드 0.02 · 기대식 0.01)
           {"t": 11 * M15, "o": 99.5, "h": 99.5, "l": 95.0, "c": 95.0, "v": 1.0}], 99.5),
         S.SP(m1=1.0, m2=1.0, lev=1, add_pct=1.0, tp_pct=1.5, sl_pct=2.0, hold_bars=1, cost=0.0))
def test_s3_pnl_bounds(pe, sp):
    """설정이 허용하는 어떤 조합에서도: 손실 ≤ 총 증거금 · 익절 손익 = 포지션 × (익절% − 비용) · 2단계는 청산 자리 아래에서만."""
    bars, e = pe
    pos, c = S.advance(S.open_pos("X", 0, bars[0], e, sp), bars, sp)
    if not c:
        return
    notional = sum(n for n, _ in c["legs"])
    assert c["pnl"] >= -c["margin"] - 1e-6                            # 어떤 허용 설정에서도 손실 ≤ 총 증거금
    if c["stage2"]:
        assert c["legs"][1][1] < c["e"] * (1 + 0.97 / sp.lev)
    if c["why"] == "익절":
        # 두 식의 부동소수 차이가 반 센트 경계에서 반올림을 가를 수 있어 한 칸(0.01)까지 같다고 본다
        assert abs(c["pnl"] - round(notional * (sp.tp_pct / 100 - sp.cost), 2)) <= 0.01 + 1e-6
    if c["why"] == "손절":
        assert c["pnl"] < 0
    assert c["pnl"] >= -c["margin"] - 1e-6


def ref_follow(m, t0, until):
    """측정 bt.follow — 봉 [t, o, h, l, c] · 신호 마감 t0 부터 · until 전 시작한 봉만."""
    c = [x[4] for x in m]
    for i in range(20, len(m)):
        if m[i][0] < t0:
            continue
        if m[i][0] >= until:
            return None
        w = c[i - 20:i]; up = sum(w) / 20 + 2 * statistics.pstdev(w)
        if m[i][2] >= up * 1.15:
            return i, max(up * 1.15, m[i][1]), up * 1.15
    return None


@settings(max_examples=300, deadline=None)
@given(st.lists(st.tuples(st.floats(-0.05, 0.05), st.floats(0, 0.35), st.floats(0, 0.05), st.sampled_from([0, 0, 0, 0.1, 0.3])),
                min_size=21, max_size=80),
       st.integers(20, 79), st.integers(1, 96))
def test_s4_entry_equals_measurement(raw, start, valid):
    m, px = [], 1.0
    for k, (d, up, dn, gap) in enumerate(raw):
        o = px * (1 + gap); c = o * (1 + d)                            # gap = 시가가 뛰어 진입 자리 위에서 시작하는 봉
        m.append([k * M15, o, max(o, c) * (1 + up), min(o, c) * (1 - dn), c])
        px = c
    t0, until = start * M15, (start + valid) * M15
    bars = [{"t": x[0], "o": x[1], "h": x[2], "l": x[3], "c": x[4], "v": 1.0} for x in m]
    ref = ref_follow(m, t0, until)
    for i in range(20, len(m)):                                       # 경계에 너무 가까운 값(부동소수 차이)은 빼고 비교
        w = [x[4] for x in m[i - 20:i]]
        trig = (sum(w) / 20 + 2 * statistics.pstdev(w)) * 1.15
        assume(abs(m[i][2] / trig - 1) > 1e-9)
    got = S.find_entry(bars, t0, until, D.Params())
    if ref is None:
        assert got is None
    else:
        assert got is not None and got[0] == ref[0] and math.isclose(got[1], ref[1], rel_tol=1e-9)


@settings(max_examples=300, deadline=None)
@given(st.dictionaries(st.sampled_from(["bdiv_short_m1", "bdiv_short_m2", "bdiv_short_lev", "bdiv_short_add_pct", "bdiv_short_tp_pct",
                                        "bdiv_short_sl_pct", "bdiv_short_hold_days", "bdiv_short_mode"]),
                       st.one_of(st.none(), st.text(max_size=8), st.sampled_from(["nan", "inf", "-inf", "1e400", "0", "-5", "2.5", "5", "3"]),
                                 st.floats(allow_nan=True, allow_infinity=True).map(str))))
def test_s5_settings_always_valid(vals):
    """설정 칸에 무엇이 들어와도 예외 없이, 판정 순서와 맞는 유한 설정을 돌려준다."""
    from unittest import mock
    from app.workers import bdiv_short_shadow as SH
    with mock.patch.object(SH.W, "_setting", lambda db, k, d: vals.get(k, d)):
        mode, sp = SH.settings(None)
    assert mode in ("off", "shadow") and S.valid(sp)


@settings(max_examples=200, deadline=None)
@given(st.lists(st.tuples(st.floats(-0.05, 0.05), st.floats(0, 0.35), st.floats(0, 0.05)), min_size=25, max_size=60),
       st.integers(20, 50), st.floats(0.1, 10))
def test_s6_entry_ignores_future_bars(raw, start, scale):
    """진입 봉 뒤의 봉을 아무렇게나 바꿔도 find_entry 결과는 같다(미래 참조 없음)."""
    bars, px = [], 1.0
    for k, (d, up, dn) in enumerate(raw):
        o = px; c = px * (1 + d)
        bars.append({"t": k * M15, "o": o, "h": max(o, c) * (1 + up), "l": min(o, c) * (1 - dn), "c": c, "v": 1.0})
        px = c
    got = S.find_entry(bars, start * M15, 10**15, D.Params())
    cut = got[0] + 1 if got else len(bars)
    changed = bars[:cut] + [{**b, "h": b["h"] * scale + b["o"], "c": b["c"] * scale, "l": min(b["l"], b["c"] * scale, b["o"])} for b in bars[cut:]]
    assert S.find_entry(changed, start * M15, 10**15, D.Params()) == got


BROKEN = [{"o": 1.0, "h": 0.5, "l": 2.0, "c": 1.0}, {"o": 0.0, "h": 1.0, "l": 0.5, "c": 1.0}, {"o": float("nan"), "h": 1, "l": 1, "c": 1},
          {"o": 1.0, "h": float("inf"), "l": 1.0, "c": 1.0}, {"o": -1.0, "h": 1, "l": -2, "c": 1}]


@settings(max_examples=300, deadline=None)
@given(st.lists(st.tuples(st.floats(-0.05, 0.05), st.floats(0, 0.35), st.floats(0, 0.05)), min_size=22, max_size=60),
       st.integers(0, 59), st.sampled_from(range(len(BROKEN))), st.sampled_from(["ohlc", "gap", "bool_t", "str_t"]), st.integers(20, 40))
def test_s7_entry_stops_at_first_broken_bar(raw, j, kind, how, start):
    """어디든(볼린저 창 안 포함) 깨진·끊긴 봉이 있으면 find_entry 는 그 앞 봉들만으로 판정한 것과 같다 — 깨진 봉 뒤로 넘어가지 않는다."""
    bars, px = [], 1.0
    for k, (d, up, dn) in enumerate(raw):
        o = px; c = px * (1 + d)
        bars.append({"t": k * M15, "o": o, "h": max(o, c) * (1 + up), "l": min(o, c) * (1 - dn), "c": c, "v": 1.0})
        px = c
    j = j % len(bars)
    if how == "ohlc":
        bars[j] = {**bars[j], **BROKEN[kind]}
    elif how == "gap":
        for b in bars[j:]:
            b["t"] += M15
        if j == 0:
            return
    elif how == "bool_t":
        bars[j] = {**bars[j], "t": True}
    else:
        bars[j] = {**bars[j], "t": "x"}
    got = S.find_entry(bars, start * M15, 10**15, D.Params())
    ref = S.find_entry(bars[:j], start * M15, 10**15, D.Params())
    assert got == ref


@settings(max_examples=300, deadline=None)
@given(paths(), st.integers(0, 119), st.sampled_from(range(len(BROKEN))))
def test_s8_advance_stops_at_broken_bar(pe, j, kind):
    bars, e = pe
    j = j % len(bars)
    broken = bars[:j] + [{**bars[j], **BROKEN[kind]}] + bars[j + 1:]
    p0 = S.open_pos("X", 0, bars[0], e, SP)
    assert S.advance(p0, broken, SP) == S.advance(p0, bars[:j], SP)


@settings(max_examples=300, deadline=None)
@given(st.dictionaries(st.sampled_from([f.name for f in __import__("dataclasses").fields(S.SP)]),
                       st.one_of(st.none(), st.booleans(), st.text(max_size=4), st.integers(-10**6, 10**12),
                                 st.floats(allow_nan=True, allow_infinity=True))))
def test_s9_saved_settings_always_valid(over):
    """Redis 에서 읽은 저장 설정이 무엇이든 sp_of 는 예외 없이 valid 설정을 돌려준다."""
    from dataclasses import asdict
    sp = S.sp_of({"sp": {**asdict(S.SP()), **over}}, S.SP())
    assert S.valid(sp)
    assert S.sp_of({"sp": "broken"}, S.SP(lev=3)) == S.SP()
