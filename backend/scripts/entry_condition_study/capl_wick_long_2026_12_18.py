"""투매 꼬리 바닥 LONG 시험 (2026-12-18 사장님 EGLDUSDT 4H 12/04~05 구간 「이 구간 최저점에 롱으로 진입할 수 있는 로직」).
EGLD 실측: 12/04 20시 UTC 4시간봉 시가 1.956 → 저가 1.581(−19%) → 종가 1.728, 거래대금 평소 ×3.4, 볼밴 하단 아래, 20봉 고점 대비 −31%.
변형 (모두 4시간봉 = 마감된 1시간봉 묶음, LONG):
  CAPC  꼬리봉 종가 진입   : 저가 < 볼밴 하단 · 20봉 고점 대비 저가 ≤ −DROP · 봉 길이 ≥ 2×ATR · 종가가 봉 아래에서 1/3 이상 회복 · 거래대금 ≥ 2×20봉 평균 → 종가 진입, 손절 = 꼬리 저가 −0.5%
  CAPH  저점 지지 뒤 진입   : CAPC 다음 봉 저가가 꼬리 저가 위 → 그 봉 종가 진입, 손절 같음
  LIMk  지정가 깔기         : 직전 봉 종가 < 하단 · RSI6 < 25 · 20봉 고점 대비 ≤ −DROP → 다음 봉에 직전 종가×(1−k) 지정가, 손절 = 체결가 −k
        (체결 봉 안에서 손절가까지 내려가면 손실로 친다 — 보수적)
청산·통계·무작위·발견/검증 = rebuild_harness 와 같음 (XA 2.5R 48봉 · XB 반 익절+트레일). 연구 전용 — 주문 없음. 숫자는 모두 Claude가 정함.
"""
from __future__ import annotations
import json, os, random, sys
from datetime import datetime, timezone
from multiprocessing import Pool
import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rebuild_harness_2026_12_17 as RH  # noqa: E402
from rebuild_vsx_2026_12_17 import bars4  # noqa: E402

DROP = float(os.environ.get("CAPL_DROP", "0.12"))
KS = (0.05, 0.08, 0.12)


def rsi(c, n=6):
    d = np.diff(c, prepend=c[0])
    up, dn = np.maximum(d, 0), np.maximum(-d, 0)
    a, b = RH.ema(up, 2 * n - 1), RH.ema(dn, 2 * n - 1)   # 와일더 평활 ≈ EMA(2n−1)
    return 100 - 100 / (1 + a / np.where(b == 0, 1e-12, b))


def trade_at(i, e, stop, h, l, c, atr, mode, same_bar_check):
    """trade() 와 같은 규칙, 진입가 e 를 받는다. same_bar_check=True 면 체결 봉 i 의 저가로 손절 먼저 본다."""
    d = max((e - stop) / e, RH.MIN_D)
    sl, tp = e * (1 - d), e * (1 + RH.TP_R * d)
    if same_bar_check and l[i] <= sl:
        return -1.0 - RH.FEE / d, i
    end = min(i + RH.HOLD, len(c) - 1)
    half, best, realized = False, e, 0.0
    for j in range(i + 1, end + 1):
        if l[j] <= sl:
            return realized + (0.5 if half else 1.0) * (sl - e) / e / d - RH.FEE / d, j
        if not half and h[j] >= tp:
            if mode == "XA":
                return RH.TP_R - RH.FEE / d, j
            half, realized, sl = True, 0.5 * RH.TP_R, e
        if half:
            best = max(best, h[j]); sl = max(sl, best - 3 * atr[j])
    return realized + (0.5 if half else 1.0) * (c[end] - e) / e / d - RH.FEE / d, end


def signals(t, v):
    o, h, l, c, vol = v.T
    n = len(c)
    mid = RH.roll(c, 20, np.mean); sd = RH.roll(c, 20, np.std); bbl = mid - 2 * sd
    tr = np.maximum(h[1:], c[:-1]) - np.minimum(l[1:], c[:-1])
    atr = np.r_[np.nan, RH.roll(tr, 14, np.mean)]; atr = np.where(np.isfinite(atr), atr, h - l)
    qv = vol * c
    qavg = RH.roll(qv, 20, np.mean); q24 = RH.roll(qv, 6, np.sum)
    hi20 = RH.roll(h, 20, np.max)
    rs = rsi(c)
    out = []   # (name, i, entry, stop, same_bar)
    for i in range(30, n - 2):
        if not (q24[i - 1] >= RH.LIQ):
            continue
        rng = h[i] - l[i]
        cap = (l[i] < bbl[i] and l[i] / hi20[i - 1] - 1 <= -DROP and rng >= 2 * atr[i - 1]
               and (c[i] - l[i]) >= rng / 3 and qv[i] >= 2 * qavg[i - 1])
        if cap:
            stop = l[i] * 0.995
            out.append(("CAPC", i, c[i], stop, False))
            if l[i + 1] > l[i]:
                out.append(("CAPH", i + 1, c[i + 1], stop, False))
        if c[i - 1] < bbl[i - 1] and rs[i - 1] < 25 and l[i - 1] / hi20[i - 2] - 1 <= -DROP:
            for k in KS:
                lim = c[i - 1] * (1 - k)
                if l[i] <= lim:
                    e = min(lim, o[i])
                    out.append((f"LIM{int(k * 100)}", i, e, e * (1 - k), True))
    return out, atr


def run_sym(sym):
    z = RH.load(sym)
    if z is None or sym == "BTCUSDT":
        return []
    t1, v1 = z
    t, v = bars4(t1, v1)
    if len(t) < 120:
        return []
    o, h, l, c, vol = v.T
    sig, atr = signals(t, v)
    mon = t // (30 * 24 * RH.H)
    rng = random.Random(hash(sym) & 0xFFFF)
    out = []
    for mode in ("XA", "XB"):
        busy: dict = {}
        for name, i, e, stop, sb in sig:
            d = (e - stop) / e
            if not (0 < d <= 0.20) or i <= busy.get(name, -1):
                continue
            r, j = trade_at(i, e, stop, h, l, c, atr, mode, sb)
            busy[name] = j
            same = np.where((mon == mon[i]) & (np.arange(len(c)) < len(c) - RH.HOLD - 1) & (np.arange(len(c)) > 30))[0]
            rb = None
            if len(same):
                q = int(same[rng.randrange(len(same))])
                rb, _ = trade_at(q, c[q], c[q] * (1 - max(d, RH.MIN_D)), h, l, c, atr, mode, False)
            out.append((name, mode, sym, int(t[i]), 1, round(float(r), 4), None if rb is None else round(float(rb), 4), round(float(d), 4)))
    return out


def main():
    syms = RH.symbols()
    with Pool(max(2, os.cpu_count() - 1)) as pl:
        res = pl.map(run_sym, syms, chunksize=4)
    rows = [x for r in res for x in r]
    reg = RH.btc_regime()
    rep = {"drop": DROP, "rows": len(rows), "cells": {}}
    names = ["CAPC", "CAPH"] + [f"LIM{int(k * 100)}" for k in KS]
    for name in names:
        for mode in ("XA", "XB"):
            sel = [x for x in rows if x[0] == name and x[1] == mode]
            cell = {"발견25-26": RH.stats([x for x in sel if x[3] >= RH.SPLIT]), "검증23-24": RH.stats([x for x in sel if x[3] < RH.SPLIT])}
            cell["장세"] = {g: {k: RH.stats([x for x in sel if reg.get(datetime.fromtimestamp(x[3] / 1000, timezone.utc).strftime("%Y-%m")) == g]).get(k)
                                for k in ("n", "expR", "edge")} for g in ("상승", "보합", "하락")}
            rep["cells"][f"{name}/{mode}"] = cell
            a, b = cell["발견25-26"], cell["검증23-24"]
            print(f"{name}/{mode:2s} | 발견 n={a.get('n')} 승={a.get('win')} E={a.get('expR')} CI={a.get('ci90_lo')} PF={a.get('pf')} edge={a.get('edge')} 손익비={a.get('avgW_avgL')} "
                  f"| 검증 n={b.get('n')} 승={b.get('win')} E={b.get('expR')} CI={b.get('ci90_lo')} PF={b.get('pf')} edge={b.get('edge')} | "
                  + " ".join(f"{g}:{v['n']}/{v['expR']}/{v['edge']}" for g, v in cell["장세"].items()), flush=True)
    egld = sorted({(x[0], datetime.fromtimestamp(x[3] / 1000, timezone.utc).strftime("%m-%d %H")) for x in rows
                   if x[2] == "EGLDUSDT" and x[3] >= int(datetime(2026, 12, 3, tzinfo=timezone.utc).timestamp() * 1000)})
    rep["egld_2026_12"] = egld
    print("EGLD 12월 신호:", egld)
    json.dump(rep, open(os.path.join(RH.HERE, f"capl_wick_long_2026_12_18_d{DROP}.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
