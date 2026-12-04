"""Fix 512 급등 정점 — 돌파 봉이 hi7 위로 너무 크게 마감한 LONG 안 함(long_max_brk). 일봉 그림자 가족만 기본 0.08."""
import pytest

from app.services import pump_flip as PF
from app.workers import pump_flip_tf_worker as T

H4 = 4 * 3_600_000


def _case(close):
    """hi7=100 · 저가 깊지 않음(dip 10%) · 마지막 봉 종가 = close."""
    bars = []
    closes = [90.0] * 60 + [close]
    for k, c in enumerate(closes):
        o = closes[k - 1] if k else c
        bars.append({"t": k * H4, "o": o, "h": max(o, c) * 1.001, "l": min(o, c) * 0.999, "c": c})
    return PF.indicators(bars)


def _watch():
    return {"mode": "WATCH", "sig_t": 0, "last_sig_t": 0, "hi7": 100.0, "peak": 100.0, "bars": 1, "prior": True, "low": 90.0}


@pytest.mark.parametrize("close,expect", [(108.0, "open"), (108.01, "skip"), (130.0, "skip"), (101.0, "open")])
def test_brk_boundary(close, expect):
    st, ev = PF.on_4h_close(_watch(), _case(close), PF.Params(long_max_brk=0.08))
    assert ev[0]["type"] == expect and ev[0]["side"] == "LONG"
    if expect == "skip":
        assert st["mode"] == "IDLE" and st["last_sig_t"] == 0 and ev[0]["why"].startswith("brk")
    else:
        assert st["mode"] == "LONG" and st["entry"] == close


def test_brk_off_by_default_and_with_dip():
    st, ev = PF.on_4h_close(_watch(), _case(130.0), PF.Params())
    assert ev[0]["type"] == "open"
    deep = dict(_watch(), low=50.0)                        # dip 50% → dip 필터가 먼저 막음
    st, ev = PF.on_4h_close(deep, _case(105.0), PF.Params(long_max_dip=0.3, long_max_brk=0.08))
    assert ev[0]["type"] == "skip" and ev[0]["why"].startswith("dip")


def test_params_and_family_defaults():
    assert PF.Params.from_dict({"long_max_brk": 0}).long_max_brk == 0.0
    assert PF.Params.from_dict({"long_max_brk": 1.5}).long_max_brk == 0.0
    assert PF.Params.from_dict({"long_max_brk": 0.08}).long_max_brk == 0.08
    pd, p1 = T.params_of(T.FAMS["1d"], ""), T.params_of(T.FAMS["1h"], "")
    assert (pd.long_max_brk, pd.long_max_dip) == (0.08, 0.0)
    assert (p1.long_max_brk, p1.long_max_dip, p1.short_min_drop) == (0.0, 0.30, 0.12)
    assert PF.Params().long_max_brk == 0.0                 # 4H 실주문 기본 끔
    assert T.params_of(T.FAMS["1d"], '{"long_max_brk": 0}').long_max_brk == 0.0
