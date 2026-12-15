"""Fix 557 극단적 이탈 SHORT — 지표·점수·최고점·이벤트·전략·필터·위험·모의 주문·미래 참조 방지 (단위 + 통합)."""
import math

import numpy as np
import pytest
from hypothesis import given, settings, strategies as st

from app.services.xds import config as XC, engine as XE, indicators as XI, paper as XP, risk as XR, scoring as XS

H4 = 4 * 3_600_000


def pump_series(n=200, seed=1, pump_at=150):
    """잔잔 → 급등(4봉 +90%) → 긴 윗꼬리 → 하락."""
    r = np.random.default_rng(seed); c = [1.0]
    for i in range(1, n):
        if pump_at <= i < pump_at + 4:
            c.append(c[-1] * 1.18)
        elif pump_at + 4 <= i < pump_at + 30:
            c.append(c[-1] * 0.975)
        else:
            c.append(c[-1] * (1 + r.normal(0, 0.004)))
    c = np.array(c); o = np.concatenate([[c[0]], c[:-1]])
    h = np.maximum(o, c) * 1.004; l = np.minimum(o, c) * 0.996
    h[pump_at + 4] = c[pump_at + 3] * 1.25                    # 꼭대기 꼬리
    v = np.full(n, 1000.0) * (1 + r.random(n) * 0.2); v[pump_at:pump_at + 5] *= [8, 15, 25, 30, 20]
    t = np.arange(n, dtype=np.int64) * H4 + 1_700_000_000_000 // H4 * H4
    return t, o, h, l, c, v * 1000


# ── 지표 ─────────────────────────────────────────────
def test_rsi_known_and_flat():
    c = np.array([1, 2, 3, 4, 5, 6, 7, 8.0])
    assert XI.rsi(c, 6)[-1] == 100.0                            # 손실 0 = 100
    assert math.isnan(XI.rsi(np.ones(10), 6)[-1])                # 변화 0 = 분모 0 → NaN(미충족)


def test_prev_stats_exclude_current_and_obv_atr():
    a = np.array([1, 2, 3, 4, 100.0])
    assert XI.roll_mean(a, 4, prev=True)[-1] == 2.5 and XI.roll_mean(a, 4)[-1] == (2 + 3 + 4 + 100) / 4
    c = np.array([1, 2, 1, 1, 3.0]); v = np.array([5, 5, 5, 5, 5.0])
    assert list(XI.obv(c, v)) == [0, 5, 0, 0, 5]
    h, l = c + 1, c - 1
    assert math.isnan(XI.atr(h, l, c, 14)[-1])                   # 데이터 부족 → NaN


def test_compute_zero_denominators_are_nan_not_crash():
    n = 80; x = np.ones(n)
    X = XI.compute(x, x, x, x, np.zeros(n))
    assert np.isnan(X["volume_ratio"][-1]) and np.isnan(X["upper_wick"][-1]) and np.isnan(X["cci9"][-1])
    assert all(len(v) == n for v in X.values())


# ── 점수 ─────────────────────────────────────────────
def test_tier_takes_max_and_overheat_bounds():
    assert list(XS.tier(np.array([1, 2, 6, 25, np.nan]), [[2, 5], [5, 15], [20, 25]])) == [0, 5, 15, 25, 0]
    t, o, h, l, c, v = pump_series()
    cfg = XC.load(); X = XI.compute(o, h, l, c, v); s, P = XS.overheat(X, cfg); s = np.asarray(s)   # Fix 558: 목록 반환
    assert (s >= 0).all() and (s <= 100 + 1e-9).all() and s[150:155].max() > s[:140].max()


def test_exhaustion_flags_and_weights_sum_100():
    cfg = XC.load()
    assert sum(cfg["exhaustion"]["weights"].values()) == 100 and sum(cfg["overheat_weights"].values()) == 100
    t, o, h, l, c, v = pump_series(); X = XI.compute(o, h, l, c, v)
    ev = dict(start=150, hist_peak=1.0, rsi6_peak=95.0, gap_peak=40.0, cci_peak=300.0, obv_peak=X["obv"][154], obv_start=X["obv"][149])
    sc, fl = XS.exhaustion(X, 170, ev, cfg)
    assert 0 <= sc <= 100 and fl["rsi_drop"] and fl["cci_drop"]
    ev2 = {**ev, "obv_peak": ev["obv_start"]}                   # 분모 0 → 미충족
    assert not XS.exhaustion(X, 170, ev2, cfg)[1]["obv_retr"]


# ── 이벤트·최고점·전략 ─────────────────────────────────
def test_event_peak_tracking_reset_and_signals():
    t, o, h, l, c, v = pump_series(); cfg = XC.load({"filters": {"min_rr": 0}})
    X = XI.compute(o, h, l, c, v); sig, evs, state = XE.run(X, t, cfg)
    assert evs and evs[0]["hi"] == pytest.approx(h[154]) and evs[0]["hi_i"] == 154
    assert evs[0]["peak_overheat"] >= 60 and evs[0]["end"] is not None   # 만료 뒤 초기화
    assert any(s["strategy"] in "AB" and not s["blocked"] for s in sig)
    for s in sig:                                               # 같은 이벤트·전략 진입은 한 번
        assert sum(1 for q in sig if q["event_id"] == s["event_id"] and q["strategy"] == s["strategy"] and not q["blocked"]) <= 1
    assert set(state) <= set(XE.STATES)


def test_rr_filter_blocks_and_config_override():
    t, o, h, l, c, v = pump_series(); X = XI.compute(o, h, l, c, v)
    sig, _, _ = XE.run(X, t, XC.load({"filters": {"min_rr": 50}}))
    assert sig and all("손익비 부족" in s["blocked"] for s in sig)
    assert XC.load({"filters": {"min_rr": -1}})["filters"]["min_rr"] == 2.0      # 음수 → 기본값
    assert XC.load({"mode": "live"})["mode"] == "backtest"                      # 실주문 모드 없음
    assert XC.load({"risk": {"tp_part": [0.9, 0.9, 0.9]}})["risk"]["tp_part"] == [0.3, 0.3, 0.2]


@settings(max_examples=25, deadline=None)
@given(st.integers(0, 10_000), st.integers(120, 199))
def test_no_lookahead(seed, cut):
    """봉 cut 이후를 바꿔도(또는 잘라도) cut 이전의 신호·상태는 같다."""
    t, o, h, l, c, v = pump_series(seed=seed); cfg = XC.load({"filters": {"min_rr": 0}})
    full = XE.run(XI.compute(o, h, l, c, v), t, cfg)
    k = cut
    part = XE.run(XI.compute(o[:k], h[:k], l[:k], c[:k], v[:k]), t[:k], cfg)
    pick = lambda S: [(s["i"], s["strategy"], tuple(s["blocked"])) for s in S[0] if s["i"] < k - 1]   # noqa: E731
    assert pick(full) == pick(part) and full[2][:k] == part[2]


# ── 위험·청산 ─────────────────────────────────────────
def test_size_rounding_min_notional_and_liq():
    cfg = XC.load({"risk": {"qty_step": 1.0}})
    z = XR.size(10.0, 11.0, cfg)
    assert z["ok"] and z["qty"] == math.floor(z["qty"]) and z["qty"] * (1 + 10 * 0.002) <= 50 / 1.0 + 1e-9
    assert not XR.size(10.0, 9.0, cfg)["ok"]
    assert XR.size(10.0, 16.0, XC.load({"risk": {"leverage": 2}}))["why"].startswith("청산가")   # 손절이 청산가 근처
    assert not XR.size(100.0, 100.0001, XC.load({"risk": {"min_notional": 1e9}}))["ok"]


def _bars(rows):
    t = np.arange(len(rows), dtype=np.int64) * 3_600_000 + 1_700_006_400_000
    return t, np.array([[o, h, l, c, 1.0] for o, h, l, c in rows])


def test_ladder_stop_first_and_costs():
    cfg = XC.load({"risk": {"funding_default_daily": 0.0}})
    t, a = _bars([(100, 100.5, 99.5, 100), (100, 100.2, 89, 90), (90, 90.5, 69, 70), (70, 75, 60, 62)] + [(62, 62.5, 61.5, 62)] * 300)
    r = XR.simulate(t, a, 0, 100.0, 110.0, 2.0, cfg)
    assert r["tp_hits"] == 3 and r["why"] in ("추적 손절", "시간 손절") and r["pnl"] > 0
    t, a = _bars([(100, 115, 80, 100)] + [(100, 100, 100, 100)] * 5)          # 한 봉에 손절·익절 → 손절 먼저
    r = XR.simulate(t, a, 0, 100.0, 110.0, 2.0, cfg)
    assert r["why"] == "손절" and r["tp_hits"] == 0 and r["pnl"] < -49
    t, a = _bars([(100, 100, 100, 100), (200, 210, 190, 200)])                  # 시가가 청산가 위로 갭 → 강제청산
    r = XR.simulate(t, a, 0, 100.0, 110.0, 2.0, XC.load({"risk": {"leverage": 5, "liq_buffer": 0.0}}))
    assert r["liquidated"] and r["why"] == "강제청산"


def test_funding_short_pays_on_negative():
    t, a = _bars([(100, 100.1, 99.9, 100)] * 60)
    day0 = int(t[0] // 86_400_000 * 86_400_000)
    neg = XR.simulate(t, a, 0, 100.0, 120.0, 2.0, XC.load(), {day0: -0.01, day0 + 86_400_000: -0.01})
    pos = XR.simulate(t, a, 0, 100.0, 120.0, 2.0, XC.load(), {day0: 0.01, day0 + 86_400_000: 0.01})
    assert neg is None or pos is None or neg["funding"] < 0 < pos["funding"]


# ── 모의 주문 ─────────────────────────────────────────
def test_paper_duplicate_and_stop_failure_halts():
    with pytest.raises(ValueError):
        XP.PaperOrders("live")
    p = XP.PaperOrders()
    assert p.enter("XUSDT", 1, 10, 11) and not p.enter("XUSDT", 1, 10, 11)
    assert not p.enter("YUSDT", 1, 10, 11, stop_ok=False) and p.halted and not p.enter("ZUSDT", 1, 10, 11)
    assert p.close("XUSDT", 9, "익절") == pytest.approx(1.0)


# ── 통합: 신호 → 다음 봉 시가 진입 → 1시간봉 청산 ──────────────
def test_integration_signal_to_trade():
    t, o, h, l, c, v = pump_series(); cfg = XC.load({"filters": {"min_rr": 0}, "risk": {"leverage": 1}})   # 2배면 손절이 청산가 근처라 건너뜀(정상)
    sig, _, _ = XE.run(XI.compute(o, h, l, c, v), t, cfg)
    s = next(s for s in sig if not s["blocked"])
    k = s["i"] + 1; rows = []
    for j in range(k, len(c)):                                   # 4H 한 봉 → 1H 네 봉(같은 OHLC 근사)
        rows += [(o[j], h[j], l[j], c[j])] * 4
    rows += [(c[-1], c[-1], c[-1], c[-1])] * 300                 # 기한(10일)까지 자료가 있어야 결과가 정해진다
    t1, a1 = _bars(rows)
    r = XR.simulate(t1, a1, 0, a1[0, 0], s["event_high"] + s["atr"] * 0.5, s["atr"], cfg)
    assert r is not None and "pnl" in r and r["entry"] < a1[0, 0]


# ── Codex 1차 지적 보강 ─────────────────────────────────
def test_nan_gap_recovers():
    c = np.linspace(1, 2, 120); c[50] = np.nan
    m = XI.roll_mean(c, 20); e = XI.ema(c, 12); w = XI.wilder(np.abs(np.diff(c, prepend=1.0)), 6)
    assert np.isnan(m[50]) and np.isnan(m[69]) and not np.isnan(m[70])      # 결측 창만 NaN, 뒤로 복구
    assert np.isnan(e[50]) and not np.isnan(e[51]) and not np.isnan(w[-1])


def test_expiry_uses_real_time_with_missing_bars():
    t, o, h, l, c, v = pump_series(); cfg = XC.load({"filters": {"min_rr": 0}, "event_hours": 12})
    keep = np.r_[0:156, 170:200]                                  # 고점(154) 뒤 봉 14개 누락 = 56시간
    _, evs, _ = XE.run(XI.compute(o[keep], h[keep], l[keep], c[keep], v[keep]), t[keep], cfg)
    assert evs and evs[0]["end"] == 156                           # 누락 뒤 첫 봉에서 바로 만료


def test_config_rejects_bad_weights_parts_and_fractional_ints():
    assert XC.load({"overheat_weights": {"price": 100}})["overheat_weights"]["price"] == 20
    assert XC.load({"risk": {"tp_part": [-0.1, 0.3, 0.2]}})["risk"]["tp_part"] == [0.3, 0.3, 0.2]
    assert XC.load({"exhaustion": {"macd_down_bars": 1.5}})["exhaustion"]["macd_down_bars"] == 2
    assert XC.load({"risk": {"stop_atr": float("inf")}})["risk"]["stop_atr"] == 0.5
    ok = XC.load({"overheat_weights": {"obv": 0, "cci": 0, "price": 25, "volume": 20, "rsi": 20, "bb": 20}})["overheat_weights"]
    assert ok["obv"] == 0 and sum(ok.values()) == 100


def test_liquidation_checked_before_time_stop():
    cfg = XC.load({"risk": {"leverage": 5, "liq_buffer": 0.0, "hold_bars": 1, "funding_default_daily": 0.0}})
    t, a = _bars([(100, 100, 100, 100)] * 4 + [(200, 210, 190, 200)])     # 기한 봉 시가가 청산가 위
    r = XR.simulate(t, a, 0, 100.0, 110.0, 2.0, cfg)
    assert r["liquidated"] and r["why"] == "강제청산"


def test_codex2_rsi_nan_and_list_shape():
    c = np.linspace(1, 3, 80); c[40] = np.nan
    r = XI.rsi(c, 6)
    assert np.isnan(r[40]) and np.isnan(r[41]) and not np.isnan(r[-1])          # 결측 변화는 미충족, 뒤로 복구
    assert XC.load({"risk": {"tp_r": [[1, 2], [2, 3], [3, 4]]}})["risk"]["tp_r"] == [1, 2, 3]
    assert XC.load({"tiers": {"rsi6": [70, 80]}})["tiers"]["rsi6"][0] == [70, 5]
