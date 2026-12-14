"""Fix 548 포지션 확장 불변식 (Hypothesis) — 실주문 판정(decide)과 그림자 재생(replay ext).
E1 확장 판정은 wait 상태 · 첫 익절 전 1단계 SHORT · −max ≤ ROI ≤ −roi · 첫 진입 그대로일 때만  E2 추가 금액 = 첫 증거금 × part
E3 재생: 확장은 많아야 한 번 · 익절 뒤에는 없다 · 확장 손절의 손실은 첫 증거금의 (1+part)×손절% 근처이고 (1+part)×100% 를 못 넘는다
E4 확장 조건에 안 닿은 길은 확장 없는 재생과 완전히 같다  E5 뒤의 봉은 결과를 못 바꾼다
"""
from decimal import Decimal as D

import pytest

pytest.importorskip("hypothesis")
from hypothesis import given  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from app.services import pump_flip_confirm as C  # noqa: E402
from app.services import pump_flip_extend as X  # noqa: E402
from tests.properties.test_pbt_pump_confirm import H1, T0, bars, walks  # noqa: E402

EXT = {"part": 0.5, "roi": 58.0, "max_roi": 70.0, "state": "wait", "tries": 0}


@given(st.sampled_from(["wait", "sent", "done", "unknown"]), st.sampled_from(["STAGE1_OPEN", "TP1_DONE_PARTIAL", "STOPPING", "STAGE1_OPEN_PARTIAL"]), st.sampled_from(["SHORT", "LONG"]),
       st.integers(1, 2), st.floats(-120, 50), st.one_of(st.just(1.0), st.floats(0.5, 2)), st.one_of(st.just(1.0), st.floats(0.5, 2)), st.floats(5, 15000), st.floats(0.01, 1), st.integers(0, 6), st.integers(0, 7200))
def test_decide(state, status, side, stage, roi, qk, tk, first, part, tries, ago):
    ext = {**EXT, "state": state, "part": part, "tries": tries, "at": 1000.0}
    avg, lev, f = D("3.7"), D(2), D(str(round(first, 2)))
    usdt, why = X.decide(ext, side=side, status=status, stage=stage, roi=D(str(roi)), qty=f * lev / avg * D(str(qk)), avg=avg, lev=lev, first=f, total=f * D(str(tk)), entry_qty=f * lev / avg, now=1000.0 + ago)
    ok = state == "wait" and status == "STAGE1_OPEN" and side == "SHORT" and stage == 1 and -70 <= roi <= -58 and abs(qk - 1) <= 0.002 and abs(tk - 1) <= 0.002 and (tries < X.MAX_TRIES or ago >= X.REST_SEC)
    if min(abs(abs(qk - 1) - 0.002), abs(abs(tk - 1) - 0.002)) < 1e-6:
        return
    assert (usdt is not None) == ok and bool(why) != ok
    if ok:
        assert abs(usdt - f * D(str(part))) <= D("0.01")


@given(st.one_of(st.none(), st.floats(allow_nan=True, allow_infinity=True), st.text(max_size=4)), st.one_of(st.none(), st.floats(allow_nan=True, allow_infinity=True), st.text(max_size=4)))
def test_broken_plan_never_orders(a, b):
    """깨진 계획·숫자에서 예외를 던지지 않고, 범위 밖 크기로는 주문하지 않는다."""
    usdt, _ = X.decide({"state": "wait", "part": a, "roi": b, "max_roi": 70.0}, side="SHORT", status="STAGE1_OPEN", stage=1, roi=D(-60), qty=D(20), avg=D(100), lev=D(2), first=D(1000), total=D(1000), entry_qty=D(20), now=0.0)
    assert usdt is None or 0 <= usdt <= 1000


@given(walks(120), st.sampled_from([1, 2]), st.floats(0.05, 1.0))
def test_replay_ext(steps, lev, part):
    rows, sl = bars(steps), 60.0 / lev
    ext, slp = (58.0, part, 60.0), 100 * (1 + sl / 100)
    z, p = C.replay(100.0, slp, T0, rows, None, lev, "손절", ext), C.replay(100.0, slp, T0, rows, None, lev)
    at = 100 * (1 + 0.58 / lev)
    if not any(x["h"] >= at for x in rows):
        assert z == p and not z["added"]                                              # E4
    if z["why"] == "손절":                                                             # 체결가는 그 봉 시가보다 유리할 수 없다(갭)
        assert z["exit_px"] >= next(x["o"] for x in rows if x["t"] + H1 == z["closed_ts"]) - 1e-9
    if z["added"] and z["why"] == "손절":
        assert z["tp_n"] == 0 or z["roi"] > -100 * (1 + part)
        if z["tp_n"] == 0:
            assert -100 * (1 + part) - 1e-9 <= z["roi"] <= -(60 * (1 + part)) + 1e-6      # 갭이 없으면 60%×(1+part)+비용
    if z["status"] == "CLOSED":
        n = (z["closed_ts"] - T0) // H1                                                # E5
        assert C.replay(100.0, slp, T0, rows[:n], None, lev, "손절", ext) == z


def test_replay_gap_over_limit_does_not_extend():
    """봉이 −70% 를 넘겨 시작하면 실주문처럼 확장 없이 시가에서 손절."""
    b = [{"t": T0, "o": 100, "h": 101, "l": 99, "c": 100, "v": 1.0, "done": True}, {"t": T0 + H1, "o": 140, "h": 145, "l": 138, "c": 141, "v": 1.0, "done": True}]
    z = C.replay(100.0, 130.0, T0, b, None, 2, "손절", (58.0, 0.5, 60.0))
    assert not z["added"] and z["exit_px"] == 140 and z["roi"] == pytest.approx(-80 - 0.2 - 0.28)


def test_replay_ext_worked_example():
    """손으로 계산: 100 → 129 에서 절반 추가(2배) → 평단 108.1 → 손절 140.6 · 손실 ≈ 첫 증거금의 90.7%."""
    b = lambda i, o, h, l, c: {"t": T0 + i * H1, "o": o, "h": h, "l": l, "c": c, "v": 1.0, "done": True}      # noqa: E731
    up = [b(0, 100, 130, 99, 128), b(1, 128, 139, 120, 135), b(2, 135, 141, 130, 140)]
    z = C.replay(100.0, 130.0, T0, up, None, 2, "손절", (58.0, 0.5, 60.0))
    avg = 1.5 / (1 / 100 + 0.5 / 129)
    assert z["added"] and z["closed_ts"] == T0 + 3 * H1 and z["exit_px"] == pytest.approx(avg * 1.3) and z["roi"] == pytest.approx(-90 - 0.2 - 0.1 - 0.39, abs=0.02)
    assert C.replay(100.0, 130.0, T0, up, None, 2)["closed_ts"] == T0 + H1               # 확장이 없으면 첫 봉에서 손절
    dn = up[:1] + [b(1, 128, 129, 93, 94), b(2, 94, 101, 94, 100)]
    y = C.replay(100.0, 130.0, T0, dn, None, 2, "손절", (58.0, 0.5, 60.0))
    assert y["added"] and y["tp_n"] == 1 and y["why"] == "추적" and y["roi"] > 0
