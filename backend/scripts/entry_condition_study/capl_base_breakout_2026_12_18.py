"""투매 바닥 뒤 수렴·돌파 LONG 시험 (2026-12-18 사장님 EGLDUSDT 4H 「첫번째 선택구간을 지나 두번째 구간에서 진입할수 있는 로직」).
EGLD 실측: 12/04 20시 투매 꼬리(저가 1.581) → 12/05~12/17 신저가 없이 1.74~1.95 옆걸음 · 볼밴 폭 9.5% 까지 좁아짐
→ 12/17 08시 UTC 봉 거래대금 2,807만(평소 ≈100배) · 1.830 → 2.134 (고가 2.416).
변형 (4시간봉, LONG, 「투매」 = capl_wick_long CAPC 조건):
  B2Q   수렴 중 중심선 회복 : 최근 120봉(20일) 안 투매 · 그 뒤 신저가 없음 · 직전 봉 볼밴 폭 ≤ 120봉 50분위이고 4봉 전보다 좁음 · 종가가 중심선을 아래→위로 넘음
                              → 종가 진입, 손절 = 최근 20봉 최저 −0.5%
  B2B   거래량 폭발 상단 돌파 : 최근 120봉 안 투매 · 신저가 없음 · 직전 봉 수렴(B2Q 와 같음) · 종가 > 직전 상단 · 거래대금 ≥ 5×20봉 평균
                              → 종가 진입, 손절 = 신호 봉 저가 −0.5%
  *_N   같은 규칙에서 「앞선 투매」 조건만 뺀 것 (투매 맥락이 값을 더하는지 대조)
청산·통계·무작위·발견/검증 = rebuild_harness 와 같음. 연구 전용 — 주문 없음. 숫자는 모두 Claude가 정함.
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
from capl_wick_long_2026_12_18 import trade_at, DROP  # noqa: E402

LOOK = 120
SQ = float(os.environ.get("CAPL_SQ", "0.5"))


def pctl_rank(a, n):
    """a[i] 가 직전 n 개(자기 포함) 안에서 몇 분위인지 (0~1)."""
    out = np.full(len(a), np.nan)
    for i in range(n - 1, len(a)):
        w = a[i - n + 1:i + 1]
        if np.isfinite(w).all():
            out[i] = (w < a[i]).mean()
    return out


def signals(t, v):
    o, h, l, c, vol = v.T
    n = len(c)
    mid = RH.roll(c, 20, np.mean); sd = RH.roll(c, 20, np.std)
    up, bbl = mid + 2 * sd, mid - 2 * sd
    bw = 4 * sd / mid
    bwr = pctl_rank(bw, LOOK)
    tr = np.maximum(h[1:], c[:-1]) - np.minimum(l[1:], c[:-1])
    atr = np.r_[np.nan, RH.roll(tr, 14, np.mean)]; atr = np.where(np.isfinite(atr), atr, h - l)
    qv = vol * c
    qavg = RH.roll(qv, 20, np.mean); q24 = RH.roll(qv, 6, np.sum)
    hi20 = RH.roll(h, 20, np.max); lo20 = RH.roll(l, 20, np.min)
    cap = np.zeros(n, bool)
    for i in range(30, n):
        rng = h[i] - l[i]
        cap[i] = (l[i] < bbl[i] and l[i] / hi20[i - 1] - 1 <= -DROP and rng >= 2 * atr[i - 1]
                  and (c[i] - l[i]) >= rng / 3 and qv[i] >= 2 * qavg[i - 1])
    out = []
    last_cap = -10 ** 9
    for i in range(LOOK + 2, n - 2):
        if cap[i - 1]:
            last_cap = i - 1
        if not (q24[i - 1] >= RH.LIQ):
            continue
        ctx = (i - last_cap <= LOOK) and (l[last_cap + 1:i + 1].min() > l[last_cap] if last_cap >= 0 and last_cap + 1 <= i else False)
        sq_prev = bwr[i - 1] <= SQ and bw[i - 1] < bw[i - 5]           # 수렴 = 폭 하위 SQ 이하 + 4봉 전보다 좁아짐 (EGLD 돌파 직전 0.38 → 30% 에서 완화, 12/18)
        if sq_prev and c[i] > mid[i] and c[i - 1] <= mid[i - 1]:
            stop = lo20[i] * 0.995
            out.append(("B2Q_N", i, c[i], stop))
            if ctx:
                out.append(("B2Q", i, c[i], stop))
        sq6 = sq_prev
        if sq6 and c[i] > up[i - 1] and qv[i] >= 5 * qavg[i - 1]:
            stop = l[i] * 0.995
            out.append(("B2B_N", i, c[i], stop))
            if ctx:
                out.append(("B2B", i, c[i], stop))
    return out, atr


def run_sym(sym):
    z = RH.load(sym)
    if z is None or sym == "BTCUSDT":
        return []
    t1, v1 = z
    t, v = bars4(t1, v1)
    if len(t) < LOOK + 60:
        return []
    o, h, l, c, vol = v.T
    sig, atr = signals(t, v)
    mon = t // (30 * 24 * RH.H)
    rng = random.Random(hash(sym) & 0xFFFF)
    out = []
    for mode in ("XA", "XB"):
        busy: dict = {}
        for name, i, e, stop in sig:
            d = (e - stop) / e
            if not (0 < d <= 0.20) or i <= busy.get(name, -1):
                continue
            r, j = trade_at(i, e, stop, h, l, c, atr, mode, False)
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
    rep = {"rows": len(rows), "cells": {}}
    for name in ("B2Q", "B2Q_N", "B2B", "B2B_N"):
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
    json.dump(rep, open(os.path.join(RH.HERE, "capl_base_breakout_2026_12_18.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
