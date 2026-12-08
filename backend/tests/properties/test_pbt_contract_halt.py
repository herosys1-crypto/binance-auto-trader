"""Fix 532 불변식.

G1 불연속 없는 봉(시가 = 직전 종가)에서는 max_gap 0.5 와 0(끔)의 신호·이전 급등 판정이 완전히 같다
G2 모든 가격을 같은 배수 k 로 곱해도 신호 판정이 같다(척도 무관)
G3 불연속이 창 밖(i−42 이전)에만 있으면 그 틈을 메운 시계열과 신호가 같다
H1 유예는 정지 계열 상태 + 시간 상한 안일 때만 (그 밖 = 옛 동작)
"""
from hypothesis import given, settings, strategies as st

from app.services import pump_flip as PF
from app.services import symbol_halt as SH

H4 = 4 * 3_600_000
step = st.floats(min_value=-0.12, max_value=0.15, allow_nan=False)


def _bars(steps, scale=1.0):
    out, px = [], 1.0
    for i, s in enumerate(steps):
        o = px
        px = max(1e-6, px * (1 + s))
        out.append({"t": i * H4, "o": o * scale, "h": max(o, px) * 1.004 * scale, "l": min(o, px) * 0.996 * scale, "c": px * scale})
    return out


OFF = PF.Params.from_dict({"max_gap": 0})
ON = PF.Params()


@settings(max_examples=60, deadline=None)
@given(st.lists(step, min_size=60, max_size=90))
def test_g1_no_gap_same_as_off(steps):
    b = PF.indicators(_bars(steps))
    for i in range(42, len(b)):
        assert PF.is_peak_signal(b, i, ON) == PF.is_peak_signal(b, i, OFF)
        assert PF.had_prior_pump(b, i, ON) == PF.had_prior_pump(b, i, OFF)


@settings(max_examples=40, deadline=None)
@given(st.lists(step, min_size=60, max_size=80), st.sampled_from([0.001, 0.125, 8.0, 1000.0]))
def test_g2_scale_invariant(steps, k):
    a = PF.indicators(_bars(steps))
    b = PF.indicators(_bars(steps, k))
    for i in range(42, len(a)):
        assert PF.is_peak_signal(a, i, ON) == PF.is_peak_signal(b, i, ON)


@settings(max_examples=40, deadline=None)
@given(st.lists(step, min_size=70, max_size=90), st.integers(min_value=1, max_value=20), st.sampled_from([3.0, 8.0, 0.2]))
def test_g3_gap_outside_window_is_ignored(steps, at, factor):
    base = _bars(steps)
    gapped = [dict(x) for x in base]
    for x in gapped[at:]:                       # at 봉부터 단위가 factor 배로 바뀜(시가에서 튐)
        for f in ("o", "h", "l", "c"):
            x[f] *= factor
    a, g = PF.indicators(base), PF.indicators(gapped)
    for i in range(max(42, at + 42 + 1), len(a)):   # 틈 k=at 이 창 (i−42, i] 밖
        assert PF.is_peak_signal(a, i, ON) == PF.is_peak_signal(g, i, ON)


@given(st.sampled_from(sorted(SH.HALT_STATUSES) + ["TRADING", "CLOSE", "DELIVERED", "X", None]),
       st.one_of(st.none(), st.integers(min_value=0, max_value=10**10)),
       st.integers(min_value=0, max_value=10**11),
       st.floats(min_value=0.5, max_value=48))
def test_h1_defer_only_when_halted_and_within_limit(status, first, now, hours):
    d, _ = SH.should_defer_stop(status, first, now, hours)
    expect = status in SH.HALT_STATUSES and (first is None or 0 <= now - first < hours * 3_600_000)
    assert d == expect
