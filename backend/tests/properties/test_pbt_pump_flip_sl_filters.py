"""Fix 511 손절 줄이기 필터 + Fix 512 돌파 과열(long_max_brk) 불변식 (Hypothesis).

F1 필터는 막기만 한다: 같은 봉을 필터 끔/켬으로 이어 돌리면 첫 「skip」 전까지 사건·상태가 완전히 같고,
   skip 이 난 봉에서 끔 쪽은 같은 방향 「open」 을 냈다(필터가 새 진입을 만들거나 가격·손절·익절을 바꾸지 않는다).
F2 skip 뒤 상태는 IDLE 이고 마지막 신호 시각을 지킨다(같은 급등 재진입은 cooldown 이 막는다).
"""
import pytest

hyp = pytest.importorskip("hypothesis")
from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from app.services import pump_flip as PF  # noqa: E402

H4 = 4 * 3_600_000
STEP = st.floats(min_value=0.8, max_value=1.25, allow_nan=False, allow_infinity=False)
SERIES = st.tuples(st.lists(STEP, min_size=45, max_size=60), st.lists(st.floats(1.05, 1.12), min_size=12, max_size=16),
                   st.lists(st.floats(0.7, 1.3), min_size=3, max_size=30)).map(lambda t: t[0] + [1.0] + t[1] + [0.93] + t[2])


def _bars(steps):
    out, px = [], 1.0
    for i, s in enumerate(steps):
        o, c = px, max(1e-6, px * s)
        out.append({"t": i * H4, "o": o, "h": max(o, c) * 1.01, "l": min(o, c) * 0.97, "c": c})
        px = c
    return PF.indicators(out)


@settings(max_examples=60, deadline=None)
@given(SERIES, st.sampled_from([0.05, 0.1, 0.3]), st.sampled_from([0.0, 0.05, 0.12, 0.3]), st.sampled_from([0.0, 0.01, 0.05, 0.2]))
def test_f1_f2_filter_only_blocks(steps, dip, drop, brk):
    b = _bars(steps)
    p0, p1 = PF.Params(), PF.Params(long_max_dip=dip, short_min_drop=drop, long_max_brk=brk)
    s0, s1 = PF.new_state(), PF.new_state()
    for i in range(42, len(b)):
        s0, e0 = PF.on_4h_close(s0, b[:i + 1], p0)
        s1, e1 = PF.on_4h_close(s1, b[:i + 1], p1)
        sk = [e for e in e1 if e["type"] == "skip"]
        if sk:
            opens = [e for e in e0 if e["type"] == "open"]
            assert len(opens) == 1 and opens[0]["side"] == sk[0]["side"]
            assert [e for e in e1 if e["type"] != "skip"] == [e for e in e0 if e["type"] != "open"]
            assert s1["mode"] == "IDLE" and s1["last_sig_t"] == s0["last_sig_t"]
            return
        assert e0 == e1
        assert {k: v for k, v in s0.items() if k != "low"} == {k: v for k, v in s1.items() if k != "low"}
