"""Fix 511 급등 정점 손절 줄이기 필터 — long_max_dip(깊게 무너진 뒤 재돌파 LONG 안 함) · short_min_drop(정점에 붙은 SHORT 안 함).

기본 0 = 끔(4H 실주문·12/15 그림자 판정 불변) · 1h/1d 그림자 가족 기본 켬.
"""
import pytest

from app.services import pump_flip as PF
from app.workers import pump_flip_tf_worker as T

H4 = 4 * 3_600_000


def _ind(closes, lows=None, highs=None):
    bars = []
    for k, c in enumerate(closes):
        o = closes[k - 1] if k else c
        bars.append({"t": k * H4, "o": o, "h": (highs or {}).get(k, max(o, c) * 1.001),
                     "l": (lows or {}).get(k, min(o, c) * 0.999), "c": c})
    return PF.indicators(bars)


def _watch(hi7=100.0, peak=100.0, low=None, bars=1, prior=False):
    st = {"mode": "WATCH", "sig_t": 0, "last_sig_t": 0, "hi7": hi7, "peak": peak, "bars": bars, "prior": prior}
    if low is not None:
        st["low"] = low
    return st


def _long_case(low_px):
    """마지막 봉이 hi7(100) 위로 마감(LONG 조건) · 이 봉 저가 = low_px."""
    closes = [50.0] * 60 + [101.0]
    return _ind(closes, lows={60: low_px})


@pytest.mark.parametrize("low,expect", [(60.0, "skip"), (75.0, "open")])
def test_long_max_dip_blocks_deep_rebreak(low, expect):
    p = PF.Params(long_max_dip=0.30)
    b = _long_case(99.0)
    st, ev = PF.on_4h_close(_watch(low=low), b, p)
    assert ev[0]["type"] == expect and ev[0]["side"] == "LONG"
    if expect == "skip":
        assert st["mode"] == "IDLE" and st["last_sig_t"] == 0          # 재신호는 cooldown 이 막는다
    else:
        assert st["mode"] == "LONG"


def test_low_tracks_current_bar_low():
    p = PF.Params(long_max_dip=0.30)
    st, ev = PF.on_4h_close(_watch(low=90.0), _long_case(65.0), p)   # 이번 봉 저가 65 → dip 35%
    assert ev[0]["type"] == "skip"


def test_filters_off_by_default_and_old_state_without_low():
    b = _long_case(10.0)
    st, ev = PF.on_4h_close(_watch(low=10.0), b, PF.Params())                 # 기본 0 = 끔
    assert ev[0]["type"] == "open"
    # 배포 전 WATCH(저가 없음): 신호 봉부터의 저가를 받은 봉에서 되살린다
    old = _watch(low=None)
    old["sig_t"] = 55 * H4                                                    # 신호 뒤 봉 저가 ≈ 49.95 → dip 50%
    st, ev = PF.on_4h_close(old, b, PF.Params(long_max_dip=0.3))
    assert ev[0]["type"] == "skip"
    shallow = _ind([90.0] * 60 + [101.0])
    st, ev = PF.on_4h_close(old, shallow, PF.Params(long_max_dip=0.3))       # 저가 ≈ 89.9 → dip 10% → 진입
    assert ev[0]["type"] == "open"


def test_zero_turns_family_filter_off():
    assert T.params_of(T.FAMS["1h"], '{"long_max_dip": 0, "short_min_drop": 0}').long_max_dip == 0.0
    assert T.params_of(T.FAMS["1h"], '{"long_max_dip": 0, "short_min_drop": 0}').short_min_drop == 0.0
    assert PF.Params.from_dict({"cooldown_ms": 0}).cooldown_ms == PF.Params().cooldown_ms   # 다른 키의 0 처리는 그대로


def test_short_min_drop(monkeypatch):
    monkeypatch.setattr(PF, "is_e3", lambda b, i: True)
    closes = [50.0] * 60 + [95.0]
    b = _ind(closes)
    p = PF.Params(short_min_drop=0.12)
    st, ev = PF.on_4h_close(_watch(peak=100.0, hi7=100.0), b, p)              # 진입 95 = 최고가 아래 5% → 막음
    assert ev[0]["type"] == "skip" and ev[0]["side"] == "SHORT" and st["mode"] == "IDLE"
    b2 = _ind([50.0] * 60 + [80.0])
    st, ev = PF.on_4h_close(_watch(peak=100.0, hi7=100.0), b2, p)             # 20% 아래 → 진입
    assert ev[0]["type"] == "open" and ev[0]["side"] == "SHORT"
    st, ev = PF.on_4h_close(_watch(peak=100.0, hi7=100.0), b, PF.Params())    # 끔이면 진입
    assert ev[0]["type"] == "open"


def test_params_bounds_and_family_defaults():
    assert PF.Params.from_dict({"long_max_dip": 0.3, "short_min_drop": 0.12}).long_max_dip == 0.3
    assert PF.Params.from_dict({"long_max_dip": 30}).long_max_dip == 0.0          # 비율 아님(≥1) → 무시
    assert PF.Params.from_dict({"short_min_drop": 0.9}).short_min_drop == 0.0     # 범위 밖 → 무시
    p1, pd = T.params_of(T.FAMS["1h"], ""), T.params_of(T.FAMS["1d"], "")
    assert (p1.long_max_dip, p1.short_min_drop, pd.long_max_dip, pd.short_min_drop) == (0.30, 0.12, 0.0, 0.0)          # Fix 512: 일봉은 dip 대신 brk
    assert PF.Params().long_max_dip == 0.0 and PF.Params().short_min_drop == 0.0  # 4H(실주문) 기본 끔


def test_skip_event_is_not_recorded_or_ordered():
    from app.workers import pump_flip_worker as W
    assert W._record(None, "X", {"type": "skip", "side": "LONG", "t": 0}, "shadow") is None
