"""포지션 위험 막대 — 「상승·하락 확률」 보정 연구 (2026-12-07 사장님 「진입한 전략에 대해서 분석된 상승과 하락을 백분율로 … 가로 막대로」).

질문: 지금 차트 점수(상승 근거 6개 − 하락 근거 6개)가 같을 때, 과거에는 +X% 가 먼저 닿았나 −X% 가 먼저 닿았나?
  · 표본: 522종목 1H 캐시, 4H 마감마다(겹침 줄이기) · 미래 48시간 1H 고가·저가로 먼저 닿은 쪽
  · X = 고정 3% 와 4H ATR14 × 2 두 가지 · 같은 1H 봉에 둘 다 = 모름(제외) · 48h 안에 아무것도 = 미도달
  · 앞·뒤 반기로 나눠 같은 방향인지 확인 (안정성)
출력: pos_risk_calib_study_2026_12_07.json (점수별 표 — 운영 보정표 후보)
"""
from __future__ import annotations

import json
import os
import sys

import numpy as np

D = os.path.join(os.path.dirname(__file__), "cache_1h_all")
H1, H4, D1 = 3_600_000, 14_400_000, 86_400_000
HORIZON = 48


def ema(x, n):
    a = 2 / (n + 1)
    out = np.empty_like(x)
    out[0] = x[0]
    for i in range(1, len(x)):
        out[i] = a * x[i] + (1 - a) * out[i - 1]
    return out


def features(t, o, h, l, c, qv):
    """각 1H 봉 마감 시점의 상승 근거 6개 · 하락 근거 6개 (그 시점까지만 사용)."""
    n = len(c)
    bull = np.zeros((n, 6), bool)
    bear = np.zeros((n, 6), bool)
    # 1H MACD
    m = ema(c, 12) - ema(c, 26)
    hist = m - ema(m, 9)
    up3 = np.zeros(n, bool)
    dn3 = np.zeros(n, bool)
    up3[3:] = (hist[3:] > hist[2:-1]) & (hist[2:-1] > hist[1:-2]) & (hist[1:-2] > hist[:-3])
    dn3[3:] = (hist[3:] < hist[2:-1]) & (hist[2:-1] < hist[1:-2]) & (hist[1:-2] < hist[:-3])
    bull[:, 1] = (hist > 0) & up3
    bear[:, 1] = (hist < 0) & dn3
    # 1H 볼밴(20,2)
    for i in range(19, n):
        w = c[i - 19:i + 1]
        mu, sd = w.mean(), w.std()
        bull[i, 4] = c[i] > mu + 2 * sd
        bear[i, 4] = c[i] < mu - 2 * sd
    # 4H 묶음 (epoch 정렬, 다 찬 봉만) → 1H 인덱스로 「마지막 마감 4H」 값
    g4 = t // H4
    last4 = {}
    rows4 = []
    i = 0
    while i < n:
        j = i
        while j < n and g4[j] == g4[i]:
            j += 1
        if j - i == 4:
            rows4.append((g4[i] * H4, o[i], h[i:j].max(), l[i:j].min(), c[j - 1], qv[i:j].sum(), j - 1))
        i = j
    if len(rows4) > 30:
        c4 = np.array([r[4] for r in rows4]); o4 = np.array([r[1] for r in rows4]); q4 = np.array([r[5] for r in rows4])
        h4 = np.array([r[2] for r in rows4]); l4 = np.array([r[3] for r in rows4])
        e20 = ema(c4, 20)
        obv = np.cumsum(np.where(c4 > o4, q4, np.where(c4 < o4, -q4, 0.0)))
        tr = np.maximum(h4[1:] - l4[1:], np.maximum(abs(h4[1:] - c4[:-1]), abs(l4[1:] - c4[:-1])))
        atr = np.full(len(c4), np.nan)
        for k in range(14, len(c4)):
            atr[k] = tr[k - 14:k].mean()
        for k, r in enumerate(rows4):
            if k < 20:
                continue
            avgq = q4[k - 20:k].mean()
            ob_m = obv[k - 20:k].mean()
            last4[r[6]] = (c4[k] > e20[k], c4[k] < e20[k], obv[k] > ob_m, obv[k] < ob_m,
                           avgq > 0 and q4[k] >= 3 * avgq and c4[k] > o4[k], avgq > 0 and q4[k] >= 3 * avgq and c4[k] < o4[k],
                           atr[k] / c4[k] if c4[k] > 0 else np.nan)
    # 일봉
    gd = t // D1
    lastd = {}
    prev = None
    i = 0
    while i < n:
        j = i
        while j < n and gd[j] == gd[i]:
            j += 1
        if j - i == 24:
            hi, lo, cl = h[i:j].max(), l[i:j].min(), c[j - 1]
            if prev is not None:
                lastd[j - 1] = (cl > prev[0], cl < prev[1])
            prev = (hi, lo)
        i = j
    f4 = (False,) * 6 + (np.nan,)
    fd = (False, False)
    atrp = np.full(n, np.nan)
    for i in range(n):
        f4 = last4.get(i, f4)
        fd = lastd.get(i, fd)
        bull[i, 0], bear[i, 0] = f4[0], f4[1]
        bull[i, 2], bear[i, 2] = f4[2], f4[3]
        bull[i, 5], bear[i, 5] = f4[4], f4[5]
        bull[i, 3], bear[i, 3] = fd[0], fd[1]
        atrp[i] = f4[6]
    return bull, bear, atrp


def first_touch(h, l, c, i, x):
    """i 마감 뒤 HORIZON 시간 안에 +x / −x 중 먼저 닿은 쪽: 1 상승, -1 하락, 0 미도달, None 같은 봉."""
    up, dn = c[i] * (1 + x), c[i] * (1 - x)
    for k in range(i + 1, min(len(c), i + 1 + HORIZON)):
        u, d = h[k] >= up, l[k] <= dn
        if u and d:
            return None
        if u:
            return 1
        if d:
            return -1
    return 0 if i + HORIZON < len(c) else None


def main():
    files = sorted(f for f in os.listdir(D) if f.endswith(".json"))
    lim = int(sys.argv[1]) if len(sys.argv) > 1 else len(files)
    recs = []                              # (t, net, bull, bear, res3, resA)
    for f in files[:lim]:
        try:
            a = np.array(json.load(open(os.path.join(D, f))), dtype=float)
        except Exception:
            continue
        if len(a) < 400:
            continue
        t = a[:, 0].astype(np.int64); o, h, l, c, qv = a[:, 1], a[:, 2], a[:, 3], a[:, 4], a[:, 5]
        bull, bear, atrp = features(t, o, h, l, c, qv)
        for i in range(200, len(c) - 1):
            if (t[i] + H1) % H4:
                continue
            r3 = first_touch(h, l, c, i, 0.03)
            ra = first_touch(h, l, c, i, 2 * atrp[i]) if atrp[i] == atrp[i] and atrp[i] > 0 else None
            recs.append((int(t[i]), int(bull[i].sum()), int(bear[i].sum()), r3, ra))
    ts = np.array([r[0] for r in recs])
    mid = np.median(ts)
    out = {"n": len(recs), "symbols": lim, "horizon_h": HORIZON, "tables": {}}
    for name, col in (("fixed3", 3), ("atr2", 4)):
        tab = {}
        for half in ("all", "first", "second"):
            rows = {}
            for r in recs:
                if half == "first" and r[0] > mid or half == "second" and r[0] <= mid:
                    continue
                net = max(-4, min(4, r[1] - r[2]))
                res = r[col]
                if res is None:
                    continue
                d = rows.setdefault(net, [0, 0, 0])
                d[0 if res == 1 else (1 if res == -1 else 2)] += 1
            tab[half] = {str(k): {"n": sum(v), "up": round(v[0] / max(1, v[0] + v[1]) * 100, 1),
                                  "none_pct": round(v[2] / max(1, sum(v)) * 100, 1)} for k, v in sorted(rows.items())}
        out["tables"][name] = tab
    json.dump(out, open(os.path.join(os.path.dirname(__file__), "pos_risk_calib_study_2026_12_07.json"), "w"), ensure_ascii=False, indent=1)
    for name in ("fixed3", "atr2"):
        print(name)
        for k in out["tables"][name]["all"]:
            a_, f_, s_ = (out["tables"][name][h].get(k, {}) for h in ("all", "first", "second"))
            print(f"  net {int(k):+d}: n {a_.get('n'):>7,}  상승 먼저 {a_.get('up')}%  (앞 {f_.get('up')} · 뒤 {s_.get('up')})  미도달 {a_.get('none_pct')}%")


if __name__ == "__main__":
    main()
