"""Fix 573 가격 대기 진입 불변식 (Hypothesis).

W1 진입은 언제나 신호보다 실제 가격이 pct% 이상 더 간 쪽에서만(숏 = 위 · 롱 = 아래), 지나침은 3% 안. 레버리지는 식에 없다.
W2 이상한 시세(None·NaN·0·음수·무한)면 진입 없음.
W3 손절은 언제나 실제 진입가의 불리한 쪽이고 익절 기준은 유리한 쪽.
W4 (실제 워커) 가격·시간·잠금 실패·주문 예외·Redis 비워짐이 어떤 순서로 와도 한 신호의 주문은 최대 한 번 · 시한 안 · 진입 구간 안.
   그리고 시한 안에서 구간에 닿고 잠금을 잡은 순간이 있었으면 반드시 주문했다(헛도는 시험이 아니다).
W5 켠 시각 전 신호·미래 신호·시한 뒤에는 대기 대상이 아니고, 그 밖에는 언제나 대상이다.
"""
import math

import pytest

pytest.importorskip("hypothesis")
from hypothesis import HealthCheck, given, settings as hsettings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from app.services import pump_flip_live as L, pump_flip_wait as PW  # noqa: E402
from app.workers import pump_flip_wait_worker as WW  # noqa: E402
from tests.test_fix544_pump_i4_live import env, settings  # noqa: E402,F401
from tests.test_fix573_pump_wait_entry import MIN, go, w  # noqa: E402,F401

SIDE = st.sampled_from(["SHORT", "LONG"])
PX = st.floats(1e-7, 1e6)
PCT = st.floats(0.5, 50)


BAD = st.sampled_from([None, 0, -0.0, -1, math.nan, math.inf, -math.inf, "x", "sNaN", True, False])


@given(SIDE, PX, PCT, st.floats(-2, 6))
def test_w1_only_past_the_level(side, base, pct, gone):
    """gone = 진입가를 지나친 폭(%) — 구간 안팎을 고르게 만든다. 안이면 반드시 진입, 밖이면 반드시 안 함."""
    tr, g = PW.trigger_price(side, base, pct), 1 if side == "SHORT" else -1
    px = tr * (1 + g * gone / 100)
    if 1e-6 < gone < PW.OVER_PCT - 1e-6:
        assert PW.reached(side, px, tr) and g * (px / base - 1) * 100 >= pct - 1e-6
    elif gone < -1e-6 or gone > PW.OVER_PCT + 1e-6:
        assert not PW.reached(side, px, tr)
    assert PW.reached(side, tr, tr)                                           # 정각


@given(st.one_of(SIDE, st.sampled_from(["short", "", None, "BOTH"])), BAD, PX)
def test_w2_bad_input_never_enters(side, bad, px):
    assert not PW.reached(side, bad, px) and not PW.reached(side, px, bad)
    if side not in PW.SIDES:
        assert not PW.reached(side, px, px)
    for a, b, c in ((bad, px, px * 1.1), (px, bad, px * 1.1), (px, px, bad)):
        with pytest.raises(ValueError):
            PW.event(side, a, now=1, sig_t=0, base=b, pct=7, row_sl=c, sl_pct=25)


@given(SIDE, PX, st.floats(0, 0.9), PX)
def test_w3b_stop_on_the_wrong_side_is_refused(side, px, width, base):
    g = 1 if side == "SHORT" else -1
    with pytest.raises(ValueError):
        PW.event(side, px, now=1, sig_t=0, base=base, pct=7, row_sl=base * (1 - g * width), sl_pct=None)


@given(SIDE, PX, st.one_of(st.none(), st.floats(3, 40)), st.floats(0.03, 0.4), PX)
def test_w3_stop_on_losing_side(side, px, sl_pct, width, base):
    g = 1 if side == "SHORT" else -1
    ev = PW.event(side, px, now=1, sig_t=0, base=base, pct=7, row_sl=base * (1 + g * width), sl_pct=sl_pct)
    assert g * (ev["sl"] - px) > 0 > g * (ev["tp"] - px) and ev["price"] == px
    assert abs(ev["sl"] / px - 1) == pytest.approx(width if sl_pct is None else sl_pct / 100, rel=1e-6)


STEP = st.tuples(st.integers(1, 600), st.floats(-12, 14), st.booleans(), st.booleans(), st.integers(0, 6))


@hsettings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(SIDE, st.lists(STEP, min_size=1, max_size=14))
def test_w4_real_worker_once_inside_window(w, side, steps):  # noqa: F811
    """한 칸 = (분, 신호가에서 유리하지 않은 쪽으로 간 %, 잠금 성공, 주문 뒤 예외, 0이면 Redis 비움)."""
    sym, g = "A" if side == "SHORT" else "B", 1 if side == "SHORT" else -1
    start = w.setdefault("start", w["now"])
    if not w.get("rows"):
        w["row"]("A", mode="shadow"); w["row"]("B", mode="shadow", side="LONG"); w["rows"] = True
    with WW.SessionLocal() as db:
        from app.models.pump_flip_trade import PumpFlipTrade as Row
        entry = int(db.query(Row.entry_ts).filter(Row.symbol == sym).scalar())
    for k in [k for k in w["r"].d if k.startswith("pumpflipi4:")]:
        w["r"].delete(k)
    w["now"], orders, now_step = start, [], {}
    must = False

    def op(db, s, ev, p, price_now=None, fam=None):
        orders.append((s, ev["price"], w["now"]))
        if now_step["boom"]:
            raise RuntimeError()
        return True, "#1"
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(L, "open_live", op)
        mp.setattr(L, "with_open_lock", lambda r, fn: fn() if now_step["lock"] else (False, "잠금"))
        mp.setattr(WW, "already_bought", lambda db, s, t: bool(orders))
        for mins, move, lock, boom, wipe in steps:
            now_step.update(lock=lock, boom=boom)
            if not wipe:
                for k in [k for k in w["r"].d if k.startswith("pumpflipi4:")]:
                    w["r"].delete(k)
            w["px"] = {"A": 100.0, "B": 100.0, sym: 100 * (1 + g * move / 100)}
            go(w, dt=mins * MIN)
            must |= lock and 7.001 < move < (10.2 if side == "SHORT" else 9.78) and 0 <= w["now"] - entry <= 72 * PW.H1_MS
    assert len(orders) <= 1
    assert all(s == sym and 0 <= t - entry <= 72 * PW.H1_MS and 7 - 1e-6 <= g * (px - 100) <= (10.2101 if side == "SHORT" else 9.7901) for s, px, t in orders)
    assert not must or orders


@given(st.integers(0, 10**10), st.integers(0, 10**10), st.integers(0, 10**10), st.floats(1, 240))
def test_w5_window_is_exact(entry, now, since, hours):
    assert PW.in_time(entry, now, since, hours) == (since <= entry <= now <= entry + hours * PW.H1_MS)
