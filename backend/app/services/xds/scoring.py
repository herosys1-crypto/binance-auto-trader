"""Fix 557 점수 — 기획서 6장 과열 점수(100) · 7장 상승 에너지 소진 점수(100). 둘은 독립 계산.
과열: 지표별 원시 점수 0~25(같은 지표의 여러 문턱은 최대값) → raw/25×weight 합. NaN 은 0점."""
from __future__ import annotations

import math


def tier(x, pairs) -> list[float]:
    """지표값 → 원시 점수(문턱 넘은 것 중 최대). NaN 은 0점. (Fix 558 순수 파이썬)"""
    out = []
    for v in x:
        v = float(v); s0 = 0.0
        if v == v:
            for t, s in pairs:
                if v >= t and s > s0:
                    s0 = float(s)
        out.append(s0)
    return out


def overheat_parts(X: dict, cfg: dict) -> dict:
    T = cfg["tiers"]; sc = T["pump_scores"]
    price = tier(X["atr_extension"], T["atr_extension"])
    for n, thr in T["pump"].items():
        price = [max(a, b) for a, b in zip(price, tier(X[f"pump_{n}"], list(zip(thr, sc))))]
    return {
        "price": price,
        "volume": tier(X["volume_ratio"], T["volume_ratio"]),
        "macd": tier(X["macd_gap_pct"], T["macd_gap_pct"]),
        "rsi": tier(X["rsi6"], T["rsi6"]),
        "cci": tier(X["cci9"], T["cci9"]),
        "obv": tier(X["obv_strength"], T["obv_strength"]),
        "bb": tier(X["bb_mid_gap_pct"], T["bb_mid_gap_pct"]),
    }


def overheat(X: dict, cfg: dict) -> tuple[list[float], dict]:
    P = overheat_parts(X, cfg); W = cfg["overheat_weights"]
    n = len(X["c"]); s = [0.0] * n
    for k in W:                                         # 가중치 순서대로 더함(numpy 판과 같은 순서)
        pk, wk = P[k], W[k]
        s = [s[i] + min(pk[i], 25) / 25 * wk for i in range(n)]
    return s, P


def overheat_label(s: float) -> str:
    return "정상" if s < 40 else "관심" if s < 60 else "과열" if s < 75 else "극단적 과열" if s < 90 else "초극단적 과열"


def exhaustion_label(s: float) -> str:
    return ("상승 진행 가능성" if s < 30 else "상승 둔화" if s < 50 else "숏 관심" if s < 60
            else "숏 준비" if s < 75 else "강한 숏 후보" if s < 90 else "다수 반전 조건 충족")


def _ok(x) -> bool:
    return x is not None and not (isinstance(x, float) and math.isnan(x))


def exhaustion(X: dict, i: int, ev: dict, cfg: dict) -> tuple[float, dict]:
    """봉 i 의 소진 점수. ev = 이벤트 최고값(hist_peak·rsi6_peak·gap_peak·cci_peak·obv_peak·obv_start)."""
    E = cfg["exhaustion"]; W = E["weights"]; f = {}
    h = X["hist"]
    hp = ev["hist_peak"]; hi = h[i]
    f["macd_decline"] = _ok(hi) and hp > 0 and (hp - hi) / hp * 100 >= E["macd_decline_pct"]
    nb = E["macd_down_bars"]
    f["macd_2down"] = i >= nb and all(_ok(h[i - k]) and _ok(h[i - k - 1]) and h[i - k] < h[i - k - 1] for k in range(nb))
    r6 = X["rsi6"][i]
    f["rsi_drop"] = _ok(r6) and ev["rsi6_peak"] - r6 >= E["rsi_drop"]
    g = X["rsi_gap"][i]; gp = ev["gap_peak"]
    f["rsi_gap_half"] = _ok(g) and gp > 0 and (gp - g) / gp * 100 >= E["rsi_gap_decline_pct"]
    cc = X["cci9"][i]
    f["cci_drop"] = _ok(cc) and ev["cci_peak"] - cc >= E["cci_drop"]
    rise = ev["obv_peak"] - ev["obv_start"]
    f["obv_retr"] = rise > 0 and (ev["obv_peak"] - X["obv"][i]) / rise * 100 >= E["obv_retr_pct"]
    o, c, v = X["o"], X["c"], X["v"]
    f["vol_shift"] = i >= 1 and c[i] < o[i] and v[i] > v[i - 1]          # OHLCV 대용: 음봉 거래량 = 매도 방향
    up = X["bb_up"]; hold = E["reentry_hold"]
    f["bb_reentry"] = any(k >= 1 and _ok(up[k]) and _ok(up[k - 1]) and c[k - 1] > up[k - 1] and c[k] < up[k]
                          for k in range(max(ev["start"], i - hold + 1), i + 1))
    uw = X["upper_wick"][i]
    f["reversal_candle"] = bool((_ok(uw) and uw >= E["wick"]) or X["shooting_star"][i] or X["bear_engulf"][i])
    f["prev_low_break"] = bool(X["prev_low_break"][i])
    return float(sum(W[k] for k, on in f.items() if on)), f
