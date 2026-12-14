"""Fix 547 1번 새 방식 불변식.

F1 처음 것: 들어간 봉 바로 앞 봉에서 지표가 모두 약세이고, 신호 순간부터 그 앞까지는 한 번도 아니었다 · 값 = 그 봉 시가.
F2 미래 무관: 진입 뒤 봉·지표를 바꿔도 진입이 같다 · 봉이 덜 왔을 때의 답은 None 이거나 나중 답과 같다(15분 먼저 봐도 다른 자리에 안 들어간다).
F3 손실 한계: 1배 손익은 −100% 아래로 안 간다 · 익절이면 +10%(비용 뺀 값), 갭 없는 손절이면 −60% 근처.
"""
import pytest

pytest.importorskip("hypothesis")
from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from app.services import pump_flip_confirm as C  # noqa: E402

H1, T0, W = C.H1, 1_790_006_400_000 // (4 * C.H1) * 4 * C.H1, 24
BARS = st.lists(st.floats(0.97, 1.03), min_size=W + 4, max_size=W + 4)
GATE = st.lists(st.booleans(), min_size=W + 4, max_size=W + 4)


def mk(mv):
    out, p = [], 100.0
    for i, m in enumerate(mv):
        c = p * m
        out.append({"t": T0 + i * H1, "o": p, "h": max(p, c) * 1.001, "l": min(p, c) * .999, "c": c, "v": 1.0, "done": True})
        p = c
    return out


@settings(deadline=None)
@given(BARS, GATE, st.integers(1, W + 4))
def test_first_and_no_lookahead(mv, gs, cut):
    r, g = mk(mv), {T0 + (i - 1) * H1: b for i, b in enumerate(gs)}        # g[T0−1h] = 신호 순간
    hit = C.find_entry(100.0, T0, r, None, W, g)
    k = next((i for i, b in enumerate(gs[:W + 1]) if b), None)
    assert hit == ("expired" if k is None else (T0 + k * H1, r[k]["o"]))
    part = C.find_entry(100.0, T0, r[:cut], None, W, {t: b for t, b in g.items() if t < r[cut - 1]["t"] + H1})
    assert part is None or part == hit
    if k is not None:
        assert C.find_entry(100.0, T0, r[:k + 1] + mk([1.0] * 3), None, W, {t: b for t, b in g.items() if t < T0 + k * H1}) == hit


@settings(deadline=None)
@given(st.lists(st.floats(0.80, 1.25), min_size=1, max_size=60))
def test_loss_is_bounded(mv):
    z = C.replay(100.0, 160.0, T0, mk(mv), 90.0, 1)
    if z["status"] != "CLOSED" or z["roi"] is None:
        return
    assert z["roi"] >= -100.0
    if z["why"] == "익절":
        assert 9.5 < z["roi"] < 10.0
    if z["why"] == "손절":
        assert z["roi"] <= -60.0
