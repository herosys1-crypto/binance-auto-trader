"""Fix 557 지표 — 기획서 3·4·5장. 모두 확정봉 기준·인과적(봉 i 값은 봉 0..i 만 씀). 「_prev」 통계는 현재 봉 제외.
데이터 부족·분모 0 은 NaN → 조건 비교에서 False(미충족)가 된다(NaN 비교는 항상 False)."""
from __future__ import annotations

import numpy as np

NAN = np.nan


def ema(a: np.ndarray, n: int) -> np.ndarray:
    """결측 봉은 NaN, 그 뒤 첫 유효값에서 다시 시작(복구)."""
    out = np.full(len(a), NAN); k = 2.0 / (n + 1)
    for i in range(len(a)):
        x = a[i]
        if x != x:
            continue
        out[i] = x if (i == 0 or out[i - 1] != out[i - 1]) else x * k + out[i - 1] * (1 - k)
    return out


def wilder(a: np.ndarray, n: int) -> np.ndarray:
    """RMA — 처음 n 개 평균으로 시작, 그 전은 NaN."""
    out = np.full(len(a), NAN); run = 0
    for i in range(len(a)):
        x = a[i]
        if x != x:
            run = 0; continue
        run += 1
        if i > 0 and out[i - 1] == out[i - 1]:
            out[i] = (out[i - 1] * (n - 1) + x) / n
        elif run >= n:                                   # 결측 뒤 연속 n 개가 모이면 다시 시작
            out[i] = a[i - n + 1:i + 1].mean()
    return out


def rsi(c: np.ndarray, n: int) -> np.ndarray:
    d = np.diff(c, prepend=np.nan)[1:]
    g = wilder(np.where(d != d, NAN, np.where(d > 0, d, 0.0)), n); l = wilder(np.where(d != d, NAN, np.where(d < 0, -d, 0.0)), n)   # 결측 변화는 NaN 유지
    with np.errstate(divide="ignore", invalid="ignore"):
        r = np.where(l == 0, np.where(g > 0, 100.0, NAN), 100 - 100 / (1 + g / l))
    return np.concatenate([[NAN], r])


def macd(c: np.ndarray, f=12, s=26, sig=9):
    line = ema(c, f) - ema(c, s); sg = ema(line, sig); h = line - sg
    warm = np.arange(len(c)) < s + sig          # 예열 전은 NaN
    line, sg, h = line.copy(), sg.copy(), h.copy()
    line[warm] = sg[warm] = h[warm] = NAN
    return line, sg, h


def roll_mean(a: np.ndarray, n: int, prev: bool = False) -> np.ndarray:
    """끝이 i(포함) 인 n 개 평균 · prev=True 면 끝이 i-1 (현재 봉 제외)."""
    a = np.asarray(a, float); out = np.full(len(a), NAN)
    if len(a) >= n:
        w = np.lib.stride_tricks.sliding_window_view(a, n).mean(axis=1)   # 결측은 그 창만 NaN
        if prev:
            out[n:] = w[:-1]
        else:
            out[n - 1:] = w
    return out


def roll_std(a: np.ndarray, n: int, prev: bool = False) -> np.ndarray:
    a = np.asarray(a, float); out = np.full(len(a), NAN)
    if len(a) >= n:
        w = np.lib.stride_tricks.sliding_window_view(a, n).std(axis=1)
        if prev:
            out[n:] = w[:-1]
        else:
            out[n - 1:] = w
    return out


def cci(h, l, c, n=9):
    tp = (h + l + c) / 3; out = np.full(len(c), NAN)
    for i in range(n - 1, len(c)):
        w = tp[i - n + 1:i + 1]; m = w.mean(); md = np.abs(w - m).mean()
        out[i] = (tp[i] - m) / (0.015 * md) if md > 0 else NAN
    return out


def obv(c, v):
    d = np.sign(np.diff(c, prepend=c[0])); d[0] = 0
    return np.cumsum(np.nan_to_num(d * v))                 # 결측 봉은 OBV 변화 0


def atr(h, l, c, n=14):
    pc = np.concatenate([[c[0]], c[:-1]])
    tr = np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc)))
    return wilder(tr, n)


def shift(a: np.ndarray, k: int) -> np.ndarray:
    out = np.full(len(a), NAN)
    if k < len(a):
        out[k:] = a[:len(a) - k]
    return out


def compute(o, h, l, c, v, wick_based: bool = False) -> dict:
    """기획서 3장 지표 일괄. 반환 dict 의 모든 배열 길이 = 봉 수.
    wick_based=True 면 가격 급등·ATR 이격·중심선 이격을 종가 대신 고가로(꼬리 급등 비교용 — 기획서 밖 변형)."""
    o, h, l, c, v = (np.asarray(x, float) for x in (o, h, l, c, v))
    line, sg, hist = macd(c)
    mid = roll_mean(c, 20); sd = roll_std(c, 20); up = mid + 2 * sd; dn = mid - 2 * sd
    a14 = atr(h, l, c, 14); ob = obv(c, v); vma20p = roll_mean(v, 20, prev=True)
    vm60p = roll_mean(v, 60, prev=True); vs60p = roll_std(v, 60, prev=True)
    rng = h - l; body_top = np.maximum(o, c)
    with np.errstate(divide="ignore", invalid="ignore"):
        X = dict(
            o=o, h=h, l=l, c=c, v=v, macd=line, signal=sg, hist=hist,
            macd_gap_pct=np.where(hist > 0, hist / c * 100, 0.0),
            rsi6=rsi(c, 6), rsi12=rsi(c, 12), rsi24=rsi(c, 24), cci9=cci(h, l, c, 9),
            obv=ob, obv_ema5=ema(ob, 5), bb_mid=mid, bb_up=up, bb_dn=dn,
            bb_mid_gap_pct=(c - mid) / mid * 100, bb_up_break_pct=(c - up) / up * 100,
            percent_b=np.where(up - dn > 0, (c - dn) / (up - dn), NAN), bbw=(up - dn) / mid * 100,
            atr14=a14, atr14_prev=shift(a14, 1), ema7=ema(c, 7), ema20=ema(c, 20),
            volume_ratio=np.where(vma20p > 0, v / vma20p, NAN), vma20_prev=vma20p,
            volume_z=np.where(vs60p > 0, (v - vm60p) / vs60p, NAN),
            upper_wick=np.where(rng > 0, (h - body_top) / rng, NAN),
        )
        X["rsi_gap"] = X["rsi6"] - X["rsi24"]
        px = h if wick_based else c
        X["bb_mid_gap_pct"] = (px - mid) / mid * 100
        X["atr_extension"] = np.where(X["atr14_prev"] > 0, (px - X["ema20"]) / X["atr14_prev"], NAN)
        ob3 = shift(ob, 3)
        X["obv_strength"] = np.where(vma20p > 0, (ob - ob3) / (vma20p * 3), NAN)
        for n in (1, 3, 6, 24):
            cn = shift(c, n); X[f"pump_{n}"] = np.where(cn > 0, (px / cn - 1) * 100, NAN)
        lower = np.minimum(o, c) - l; body = np.abs(c - o)
        X["shooting_star"] = (X["upper_wick"] >= 0.6) & (np.where(rng > 0, lower / rng, 1) <= 0.1) & (np.where(rng > 0, body / rng, 1) <= 0.3)
        po, pc = shift(o, 1), shift(c, 1)
        X["bear_engulf"] = (c < o) & (pc > po) & (o >= pc) & (c <= po)
        X["prev_low_break"] = c < shift(l, 1)
    return X
