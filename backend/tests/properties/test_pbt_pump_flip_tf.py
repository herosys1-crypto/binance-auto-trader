"""Fix 509 봉 길이 tf_ms 불변식 (Hypothesis).

T1 봉 길이는 진입 시각만 바꾼다: 같은 봉 모양을 tf 간격으로 놓고 on_4h_close(…, tf_ms=tf) 를 이어 돌리면
   사건의 종류·방향·가격·손절·익절·hi7 과 상태 전이는 4H 와 같고, 진입 시각 = 그 봉 시작 + tf.
T2 기본 인자 = 4H: tf_ms 를 안 주면 tf_ms=4H 와 결과가 완전히 같다(기존 4H 실주문 경로 불변).
"""
import pytest

hyp = pytest.importorskip("hypothesis")
from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from app.services import pump_flip as PF  # noqa: E402

H1, H4, D1 = 3_600_000, 4 * 3_600_000, 86_400_000
STEP = st.floats(min_value=0.8, max_value=1.25, allow_nan=False, allow_infinity=False)


def _bars(steps, tf, t0):
    out, px = [], 1.0
    for i, s in enumerate(steps):
        o, c = px, max(1e-6, px * s)
        out.append({"t": t0 + i * tf, "o": o, "h": max(o, c) * 1.01, "l": min(o, c) * 0.99, "c": c})
        px = c
    return out


def _run(steps, tf, p, default=False):
    b = PF.indicators(_bars(steps, tf, 0))
    st_, out = PF.new_state(), []
    for i in range(42, len(b)):
        st_, ev = PF.on_4h_close(st_, b[:i + 1], p) if default else PF.on_4h_close(st_, b[:i + 1], p, tf_ms=tf)
        out.append((i, st_, ev))
    return out


def _strip(x, tf):
    """시각 필드를 봉 번호로 바꿔 봉 길이와 무관한 모양으로."""
    if isinstance(x, dict):
        return {k: (round(v / tf, 9) if k in ("t", "entry_t", "sig_t", "last_sig_t") and isinstance(v, (int, float)) else _strip(v, tf))
                for k, v in x.items()}
    if isinstance(x, list):
        return [_strip(v, tf) for v in x]
    return x


# 신호가 나오도록 급등 구간을 섞는다
SERIES = st.tuples(st.lists(STEP, min_size=45, max_size=60), st.lists(st.floats(1.05, 1.12), min_size=12, max_size=16),
                   st.lists(STEP, min_size=3, max_size=25)).map(lambda t: t[0] + t[1] + [0.93] + t[2])


@settings(max_examples=40, deadline=None)
@given(SERIES, st.sampled_from([H1, D1]))
def test_t1_tf_changes_only_entry_time(steps, tf):
    # cooldown·hold 는 시간 기준이라 봉 길이에 따라 달라진다 → 봉 수로 같게 맞춘 Params 로 모양만 비교
    p4 = PF.Params(cooldown_ms=10 * H4, hold_ms=10 * H4)
    pt = PF.Params(cooldown_ms=10 * tf, hold_ms=10 * tf)
    a, b = _run(steps, H4, p4), _run(steps, tf, pt)
    for (i, sa, ea), (_, sb, eb) in zip(a, b):
        assert _strip(sa, H4) == _strip(sb, tf) and _strip(ea, H4) == _strip(eb, tf)
        for e in eb:
            if e["type"] == "open":
                assert e["t"] == i * tf + tf and sb["entry_t"] == e["t"]


@settings(max_examples=40, deadline=None)
@given(SERIES)
def test_t2_default_is_4h(steps):
    p = PF.Params()
    assert _run(steps, H4, p, default=True) == _run(steps, H4, p)
