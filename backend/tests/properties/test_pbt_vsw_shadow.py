"""Fix 560 거래량 폭발 윗꼬리 SHORT 그림자 청산 재생 — 속성 시험(손익 계산 불변식, CLAUDE.md 규칙 6)."""
from __future__ import annotations

from hypothesis import given, settings, strategies as st

from app.services import vsw as V

H1 = V.H1
T0 = 20802 * 86_400_000


_hb = st.builds(lambda o, up, dn: {"o": o, "h": o * (1 + up), "l": o * (1 - dn), "c": o},
                st.floats(0.5, 2.0), st.floats(0, 0.3), st.floats(0, 0.3))


@settings(max_examples=300, deadline=None)
@given(st.lists(_hb, max_size=300), st.floats(0.5, 2.0), st.floats(0.01, 0.5))
def test_replay_props(hb, e, gap):
    """불변식: ① 닫혔으면 손실은 (손절 또는 갭 시가) 까지 · 이익은 15% 익절(또는 갭 시가)에서 멈춤 ② 닫힌 봉 뒤 봉은 결과를 안 바꿈 ③ 기한 넘으면 반드시 닫힘."""
    sl = e * (1 + gap)
    hrs = [{**b, "t": T0 + k * H1} for k, b in enumerate(hb)]
    z = V.replay("vsw", T0, e, sl, hrs)
    if z is None:
        assert len(hrs) <= 240 and all(b["h"] < sl and b["l"] > e * 0.85 for b in hrs)
        return
    k = (z["t"] - T0) // H1
    o = hrs[k]["o"]
    assert z["px"] == {"손절": max(o, sl), "익절": min(o, e * 0.85), "기한": o}[z["why"]]
    assert abs(z["roi"] - ((e - z["px"]) / e * 200 - 0.4)) < 1e-9
    assert V.replay("vsw", T0, e, sl, hrs[:k + 1]) == z
    if z["why"] == "익절":
        assert z["roi"] >= 30 - 0.4 - 1e-9
