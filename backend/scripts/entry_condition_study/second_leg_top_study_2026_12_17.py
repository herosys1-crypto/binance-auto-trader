"""2차 급등 정점 SHORT 시험 (2026-12-17 사장님 「이렇게 올라서 고점일때 진입하는 로직을 기획해서 테스트해줘」 — JELLYJELLYUSDT 처럼
이미 한 달 새 크게 오른 코인이 한 번 더 솟은 뒤 꺾일 때). 연구 전용 — 주문·DB·설정 변경 없음. 숫자는 모두 Claude가 정함.

자료: 1시간봉 캐시 3묶음을 종목별로 이어 붙임
  cache_1h_vision (2023-01~2024-11, 상장폐지 포함 = 1번을 만들 때 안 본 자료)
  cache_1h_old    (2024-12~2026-06) · cache_1h_all (2026-06~2026-12)
4시간봉은 UTC 0·4·8… 에 맞춰 1시간봉 4개를 묶는다. 청산은 1시간봉 고가·저가(한 봉에 손절·익절 둘 다면 손절 — 보수).

신호(4H 마감 봉 i) — 1번(48h ×2.0)과 달리 「앞선 상승 추세 + 새 다리」:
  ① 30일 상승: close[i-1] / 30일(180봉) 최저가 ≥ T30
  ② 새 다리: close[i-1] / close[i-13] ≥ R48 (48시간)
  ③ 최근 4봉 고가가 30일 최고가
  ④ 직전 3봉 RSI6 최고 ≥ RSI
  ⑤ 봉 i 음봉 이고 close < close[i-1]
진입: 신호 뒤 12봉 안에 4H MACD 막대가 2봉 연속 줄어든 봉 k 마감 (그 전에 종가가 고점을 넘으면 취소) — 1번과 같은 방식
청산: 손절 min(고점×1.02, 진입×1.25) · 익절 진입×0.875 · 기한 10일 · 2배 · 수수료 왕복 0.1%(명목) 반영
한 종목 한 포지션 · 신호 뒤 10일 쿨다운. 1번 기준(48h ≥2.0 · 볼밴 폭 ≥1.0)에도 걸리는 신호는 「1번과 겹침」으로 따로 센다.
"""
from __future__ import annotations

import glob
import json
import os
import random
import sys
from datetime import datetime, timezone

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
H = 3_600_000
DIRS = ("cache_1h_vision", "cache_1h_old", "cache_1h_all")
GRID = [(t30, r48, rsi) for t30 in (1.8, 2.5) for r48 in (1.3, 1.5) for rsi in (75.0, 85.0)]
LEV, FEE = 2.0, 0.10


def year(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).year


def load(sym):
    rows = {}
    for d in DIRS:
        f = os.path.join(HERE, d, sym + ".json")
        if os.path.exists(f):
            try:
                for r in json.load(open(f)):
                    rows[int(r[0])] = [float(x) for x in r[1:5]]
            except (ValueError, TypeError):
                pass
    if len(rows) < 24 * 40:
        return None
    t = np.array(sorted(rows), dtype=np.int64)
    v = np.array([rows[x] for x in t])
    return t, v


def to4h(t, v):
    out_t, out = [], []
    i = int(np.argmax(t % (4 * H) == 0))
    while i + 3 < len(t):
        if t[i + 3] - t[i] == 3 * H:
            blk = v[i:i + 4]
            out_t.append(t[i]); out.append([blk[0, 0], blk[:, 1].max(), blk[:, 2].min(), blk[3, 3]])
            i += 4
        else:
            i += 1
            while i < len(t) and t[i] % (4 * H):
                i += 1
    return np.array(out_t, dtype=np.int64), np.array(out)


def ema(a, n):
    k = 2 / (n + 1); o = np.empty_like(a); o[0] = a[0]
    for j in range(1, len(a)):
        o[j] = a[j] * k + o[j - 1] * (1 - k)
    return o


def rsi(c, n=6):
    d = np.diff(c, prepend=c[0]); g = np.clip(d, 0, None); l = np.clip(-d, 0, None)
    ag = np.empty_like(c); al = np.empty_like(c); ag[0] = al[0] = 0
    for j in range(1, len(c)):
        ag[j] = (ag[j - 1] * (n - 1) + g[j]) / n; al[j] = (al[j - 1] * (n - 1) + l[j]) / n
    return np.where(al == 0, 100.0, 100 - 100 / (1 + ag / np.where(al == 0, 1, al)))


def bbw(c, n=20):
    w = np.full_like(c, np.nan)
    for j in range(n - 1, len(c)):
        x = c[j - n + 1:j + 1]; m = x.mean()
        w[j] = 4 * x.std() / m if m else np.nan
    return w


def prep(sym):
    z = load(sym)
    if z is None:
        return None
    t1, v1 = z
    t4, v4 = to4h(t1, v1)
    if len(t4) < 250:
        return None
    o, h, l, c = v4.T
    macd = ema(c, 12) - ema(c, 26); hist = macd - ema(macd, 9)
    return {"sym": sym, "t1": t1, "v1": v1, "t4": t4, "o": o, "h": h, "l": l, "c": c, "rsi": rsi(c), "hist": hist, "w": bbw(c),
            "ix1": {int(x): k for k, x in enumerate(t1)}}


def signals(S, t30, r48, rmin, cool_bars=60):
    o, h, l, c, rs, hist, w = S["o"], S["h"], S["l"], S["c"], S["rsi"], S["hist"], S["w"]
    out, cool = [], -1
    for i in range(200, len(c) - 1):
        if i <= cool:
            continue
        lo30 = l[i - 180:i].min(); hi30 = h[i - 180:i + 1].max()
        if not (c[i - 1] / lo30 >= t30 and c[i - 1] / c[i - 13] >= r48):
            continue
        if h[i - 3:i + 1].max() < hi30 or rs[i - 3:i].max() < rmin:
            continue
        if not (c[i] < o[i] and c[i] < c[i - 1]):
            continue
        peak = h[i - 3:i + 1].max()
        k = None
        for j in range(i, min(i + 13, len(c) - 1)):
            if j > i and c[j] > peak:
                break
            if hist[j] < hist[j - 1] < hist[j - 2]:
                k = j; break
        if k is None:
            continue
        one = bool(c[i - 1] / c[i - 13] >= 2.0 and (w[i - 1] or 0) >= 1.0)
        out.append({"i": i, "k": k, "peak": float(peak), "one": one})
        cool = i + cool_bars
    return out


def signals_all(S, t30, r48, rmin):
    """쿨다운 없이 모든 신호(사장님 방식 시험에서 두 번째 고점 신호를 찾을 때)."""
    return signals(S, t30, r48, rmin, cool_bars=0)


def simulate(S, sg, busy_until):
    k = sg["k"]; e = float(S["c"][k]); T = int(S["t4"][k]) + 4 * H
    if T <= busy_until:
        return None
    sl = min(sg["peak"] * 1.02, e * 1.25); tp = e * 0.875; end = T + 10 * 24 * H
    j = S["ix1"].get(T)
    if j is None:
        return None
    v1, t1 = S["v1"], S["t1"]; x, why, tx = None, "기한", T
    while j < len(t1) and t1[j] < end:
        op, hi, lo, cl = v1[j]
        if op >= sl:
            x, why = op, "손절(갭)"
        elif hi >= sl:
            x, why = sl, "손절"
        elif lo <= tp:
            x, why = tp, "익절"
        tx = int(t1[j])
        if x is not None:
            break
        j += 1
    if x is None:
        x = float(v1[min(j, len(t1) - 1)][3]); why = "기한" if j < len(t1) else "자료 끝(상폐 등)"
    roi = (e - x) / e * LEV * 100 - FEE * LEV
    return {"sym": S["sym"], "T": T, "y": year(T), "e": e, "x": float(x), "why": why, "roi": round(roi, 2), "one": sg["one"], "out": tx}


def stats(v):
    if not v:
        return {"n": 0}
    p = [x["roi"] for x in v]; rnd = random.Random(7)
    bs = sorted(np.mean([rnd.choice(p) for _ in p]) for _ in range(1000))
    return {"n": len(p), "win": round(100 * sum(x > 0 for x in p) / len(p), 1), "avg": round(float(np.mean(p)), 2),
            "sum": round(float(sum(p)), 1), "worst": round(min(p), 1), "ci90": [round(bs[50], 2), round(bs[949], 2)]}


def groups(v):
    return {"안 본 2023": stats([x for x in v if x["y"] == 2023]), "안 본 2024": stats([x for x in v if x["y"] == 2024]),
            "안 본 합": stats([x for x in v if x["y"] <= 2024]), "2025~2026": stats([x for x in v if x["y"] >= 2025]),
            "1번과 안 겹침": stats([x for x in v if not x["one"]]), "전체": stats(v)}


if __name__ == "__main__":
    syms = sorted({os.path.basename(f)[:-5] for d in DIRS for f in glob.glob(os.path.join(HERE, d, "*.json"))})
    syms = [s for s in syms if s.endswith("USDT") and not s.startswith(("BTC", "ETH"))]
    print("종목", len(syms), flush=True)
    DATA = [S for S in (prep(s) for s in syms) if S]
    print("자료 준비", len(DATA), flush=True)
    res = []
    for t30, r48, rmin in GRID:
        trades = []
        for S in DATA:
            busy = -1
            for sg in signals(S, t30, r48, rmin):
                tr = simulate(S, sg, busy)
                if tr:
                    trades.append(tr); busy = tr["out"]
        g = groups(trades)
        res.append({"t30": t30, "r48": r48, "rsi": rmin, "groups": g, "why": {w: sum(x["why"] == w for x in trades) for w in {x["why"] for x in trades}}})
        a, b, n1 = g["안 본 합"], g["2025~2026"], g["1번과 안 겹침"]
        print(f"30일 ×{t30} · 48h ×{r48} · RSI {rmin:.0f} | 안 본 {a.get('n',0)}건 건당 {a.get('avg','-')} 승 {a.get('win','-')}% 구간 {a.get('ci90','-')}"
              f" | 25~26 {b.get('n',0)}건 건당 {b.get('avg','-')} 승 {b.get('win','-')}% | 1번 밖 {n1.get('n',0)}건 건당 {n1.get('avg','-')}", flush=True)
    for x in res:   # 채택 후보(Claude가 정함): 안 본 자료·최근 둘 다 건당 > 0, 안 본 쪽 90% 구간 하단 > 0, 1번 밖 거래도 건당 > 0, 각 20건 이상
        a, b, n1 = x["groups"]["안 본 합"], x["groups"]["2025~2026"], x["groups"]["1번과 안 겹침"]
        x["adopt"] = bool(a.get("n", 0) >= 20 and b.get("n", 0) >= 20 and a["avg"] > 0 and b["avg"] > 0 and a["ci90"][0] > 0 and n1.get("avg", -1) > 0)
    json.dump({"made": "2026-12-17", "grid": res}, open(os.path.join(HERE, "second_leg_top_study_2026_12_17.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("채택 후보:", [(x["t30"], x["r48"], x["rsi"]) for x in res if x["adopt"]] or "없음")
