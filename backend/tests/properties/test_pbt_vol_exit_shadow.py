"""Fix 527 거래량 역방향 봉 신호 불변식 (Hypothesis).

K1 mult 를 키우면 신호가 생길 수 없다 · 생기면 더 낮은 mult 의 첫 신호가 같거나 더 이르다.
K2 신호 봉은 늘 진입 뒤 두 번째 봉 이후(t ≥ entry_ts + 1h)이고 after_t 보다 뒤다.
K3 tp1_done 이면 신호 없음 · 신호 봉까지 TP1 가격에 닿은 봉이 없다(이어 보기는 앞 봉에 TP1 이 없을 때만 — 워커 계약).
K4 roi 는 방향에 대칭이고 레버리지에 선형이다.
"""
import pytest

hyp = pytest.importorskip("hypothesis")
from hypothesis import given  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from app.workers import vol_exit_shadow_worker as V  # noqa: E402

H = V.H1
E = 100 * H
BAR = st.tuples(st.floats(-0.08, 0.08), st.floats(0, 0.05), st.floats(0, 0.05), st.floats(0, 1000))


def build(steps):
    bars, px = [], 100.0
    for i, (d, up, dn, v) in enumerate(steps):
        o, c = px, px * (1 + d)
        bars.append({"t": E - 21 * H + i * H, "o": o, "h": max(o, c) * (1 + up), "l": min(o, c) * (1 - dn), "c": c, "v": v})
        px = c
    return bars


@given(st.lists(BAR, min_size=21, max_size=60), st.sampled_from(["SHORT", "LONG"]), st.floats(1.5, 10), st.floats(1.5, 10),
       st.floats(0.5, 5), st.floats(0, 20), st.one_of(st.none(), st.integers(0, 40)))
def test_scan_invariants(steps, side, m1, m2, body, loss, after_k):
    bars = build(steps)
    lo, hi = sorted((m1, m2))
    after_t = None if after_k is None else E + (after_k - 2) * H
    cfg = lambda m: {"mult": m, "body_pct": body, "loss_roi": loss}
    a = V.scan(bars, E, 100.0, side, 2, cfg(lo), after_t=after_t)["sig"]
    b = V.scan(bars, E, 100.0, side, 2, cfg(hi), after_t=after_t)["sig"]
    if b is not None:                                                       # K1
        assert a is not None and a["t"] <= b["t"]
    for s in (a, b):
        if s is not None:
            assert s["t"] >= E + H and (after_t is None or s["t"] > after_t)   # K2
            seen = [x for x in bars if E <= x["t"] <= s["t"]]
            # K3 — 워커 호출 계약: 이어 보기(after_t)는 그 앞 봉에서 TP1 을 못 봤을 때만 한다(volexit:st tp1=True 면 건너뜀).
            #   앞 봉에서 이미 TP1 이면 워커는 scan 을 부르지 않으므로 그 입력은 K3 대상이 아니다(2026-12-08 반례로 모델 정정).
            prior_tp1 = after_t is not None and V.tp1_reached([x for x in bars if E <= x["t"] <= after_t], 100.0, side, 2)
            if not prior_tp1:
                assert not V.tp1_reached(seen, 100.0, side, 2)              # K3
            else:
                assert not V.tp1_reached([x for x in seen if x["t"] > after_t], 100.0, side, 2)   # 이어 본 구간 안에서는 늘 성립
            assert s["roi"] <= -loss + 1e-9
    assert V.scan(bars, E, 100.0, side, 2, cfg(lo), tp1_done=True)["sig"] is None


@given(st.floats(0.01, 1000), st.floats(0.01, 1000), st.integers(1, 125))
def test_roi_symmetry_linear(px, e, lev):
    assert V.roi(px, e, "LONG", lev) == pytest.approx(-V.roi(px, e, "SHORT", lev))
    assert V.roi(px, e, "LONG", lev) == pytest.approx(V.roi(px, e, "LONG", 1) * lev)
