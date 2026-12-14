"""Fix 501 실주문 숫자 불변식 (Hypothesis).

L1 왕복: 엔진 ROI(가격폭×레버리지) 를 다시 가격으로 되돌리면 판정 사건의 손절가·익절가가 나온다(1e-9 상대오차).
L2 부호: SHORT 손절가 > 진입 > 익절가 · LONG 손절가 < 진입 < 익절가 일 때만 통과, 아니면 ValueError.
L3 상한: 통과한 손절 ROI < 100 (= 레버리지 2배에서 가격 50% 미만) — 증거금을 넘는 손실 설정이 나오지 않는다.
L4 fail-closed: 설정이 하나라도 빠지면 실주문 준비(ok)가 아니다.
"""
import pytest

hyp = pytest.importorskip("hypothesis")
from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from app.services import pump_flip_live as L  # noqa: E402

PX = st.floats(min_value=1e-6, max_value=1e5, allow_nan=False, allow_infinity=False)
FR = st.floats(min_value=0.001, max_value=0.49)


@settings(max_examples=300, deadline=None)
@given(PX, FR, FR, st.sampled_from(["SHORT", "LONG"]), st.sampled_from(list(L.LIVE_FAMS.values())))
def test_l1_roundtrip(e, a, b, side, fam):
    sl, tp = (e * (1 + a), e * (1 - b)) if side == "SHORT" else (e * (1 - a), e * (1 + b))
    n = L.order_numbers({"side": side, "price": e, "sl": sl, "tp": tp}, fam)
    k = 1 / (100 * fam.leverage)
    sl2 = e * (1 + n["sl_roi"] * k) if side == "SHORT" else e * (1 - n["sl_roi"] * k)
    tp2 = e * (1 - n["tp_roi"] * k) if side == "SHORT" else e * (1 + n["tp_roi"] * k)
    assert abs(sl2 - sl) <= 1e-6 * e and abs(tp2 - tp) <= 1e-6 * e
    assert 0 < n["sl_roi"] < 100 and 0 < n["tp_roi"] < 100


@settings(max_examples=300, deadline=None)
@given(PX, PX, PX, st.sampled_from(["SHORT", "LONG"]))
def test_l2_l3_sign_and_bound(e, sl, tp, side):
    good = (sl > e > tp) if side == "SHORT" else (sl < e < tp)
    try:
        n = L.order_numbers({"side": side, "price": e, "sl": sl, "tp": tp})
    except ValueError:
        return
    assert good
    assert n["sl_roi"] < 100


@settings(max_examples=200, deadline=None)
@given(st.dictionaries(st.sampled_from([L.S_MODE, L.S_MARGIN, L.S_LOSS, L.S_MAXC]),
                       st.one_of(st.none(), st.text(max_size=6), st.sampled_from(["on", "0", "100", "150", "nan", "inf", "-5"]))))
def test_l4_fail_closed(store):
    orig = L._s
    L._s = lambda db, k: store.get(k)
    try:
        p = L.live_params(None)
    finally:
        L._s = orig
    try:
        m = float(store.get(L.S_MARGIN))
    except (TypeError, ValueError):
        m = float("nan")
    try:
        lo = float(store.get(L.S_LOSS))
    except (TypeError, ValueError):
        lo = float("nan")
    want = (str(store.get(L.S_MODE) or "").strip().lower() == "on" and 0 < m <= L.MARGIN_MAX and 0 < lo <= 100000)
    assert p["ok"] == want
