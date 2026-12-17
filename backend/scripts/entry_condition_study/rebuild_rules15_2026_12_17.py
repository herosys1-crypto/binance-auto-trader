"""전략 재검정 3차 — 가상매매 규칙(chart_learning.RULES 전부: 우리 학습 규칙 + 외부 전략 가상 규칙)을 같은 틀로 (2026-12-17).
자료: cache_15m_vision 큰 종목 40개 · 15분봉 2024-11 ~ 2026-10. 판정 = 운영 paper_trading.Series.ctx + Rule.fn 그대로.
  (일봉 규칙은 그 시각까지 닫힌 일봉만 넣음 — 미래 참조 없음 · confirm_peak_111 은 Redis·외부 분석기를 써서 제외)
손절(공통 구조, Claude가 정함) = 직전 12봉(3시간) 고점 +0.2%(SHORT) / 저점 −0.2%(LONG) · 하한 1.5% · 상한 6%.
청산·비용·무작위 대비 = rebuild_harness 와 같음(만료만 48시간 = 15분봉 192개).
나누기: 발견 = 2025-11 ~ 2026-10 · 검증 = 2024-11 ~ 2025-10 (15분 자료엔 2023~24 가 없음 — 1시간 검정보다 약함).
연구 전용 — 주문 없음.
"""
from __future__ import annotations
import bisect, csv, dataclasses, glob, json, os, random, sys
from collections import defaultdict
from datetime import datetime, timezone
from multiprocessing import Pool
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "..")))
import rebuild_harness_2026_12_17 as RH  # noqa: E402
RH.HOLD = 192
from app.services import chart_learning as CL, paper_trading as PT  # noqa: E402

SPLIT = int(datetime(2025, 11, 1, tzinfo=timezone.utc).timestamp() * 1000)
M15 = 900_000
SKIP = {"confirm_peak_111"}


def load(sym):
    rows = []
    for f in sorted(glob.glob(os.path.join(HERE, "cache_15m_vision", f"{sym}-15m-*.csv"))):
        with open(f) as fh:
            r = csv.reader(fh); next(r, None)
            rows += [[int(x[0]), float(x[1]), float(x[2]), float(x[3]), float(x[4]), float(x[5])] for x in r if x and x[0].isdigit()]
    rows.sort(key=lambda x: x[0])
    out, last = [], -1
    for x in rows:
        if x[0] != last:
            out.append(x); last = x[0]
    return out


def agg(rows, ms):
    out, cur = [], None
    for t, o, h, l, c, v in rows:
        b = t - t % ms
        if cur is None or cur[0] != b:
            if cur: out.append(cur)
            cur = [b, o, h, l, c, v]
        else:
            cur[2] = max(cur[2], h); cur[3] = min(cur[3], l); cur[4] = c; cur[5] += v
    if cur: out.append(cur)
    return out


def run_sym(sym):
    rows = load(sym)
    if len(rows) < 3000:
        return []
    k4 = agg(rows, 4 * 3600_000)
    k1d = agg(rows, 86_400_000)
    d_close = [b[0] + 86_400_000 for b in k1d]
    s = PT.Series.build(rows, k4)
    t = np.array([r[0] for r in rows]); o, h, l, c, vol = (np.array([r[k] for r in rows]) for k in range(1, 6))
    tr = np.maximum(h[1:], c[:-1]) - np.minimum(l[1:], c[:-1])
    atr = np.r_[np.nan, RH.roll(tr, 14, np.mean)]; atr = np.where(np.isfinite(atr), atr, h - l)
    mon = t // (30 * 24 * 3600_000)
    rng = random.Random(hash(sym) & 0xFFFF)
    rules = [r for r in CL.RULES if r.key not in SKIP]
    busy = defaultdict(lambda: -1)
    out = []
    n = len(c)
    for j in range(1000, n - 2):
        ctx = s.ctx(j)
        nd = bisect.bisect_right(d_close, int(t[j]) + M15)
        ctx = dataclasses.replace(ctx, kl1d=k1d[max(0, nd - 60):nd])
        for r in rules:
            if j <= busy[r.key]:
                continue
            try:
                if not r.fn(ctx):
                    continue
            except Exception:
                continue
            sg = 1 if r.side == "LONG" else -1
            stop = l[j - 11:j + 1].min() * 0.998 if sg > 0 else h[j - 11:j + 1].max() * 1.002
            d = abs(c[j] - stop) / c[j]
            if d > 0.06:
                continue
            same = np.where((mon == mon[j]) & (np.arange(n) < n - RH.HOLD - 1) & (np.arange(n) > 1000))[0]
            q = int(same[rng.randrange(len(same))]) if len(same) else None
            for mode in ("XA", "XB"):
                rr_, k = RH.trade(j, sg, stop, h, l, c, atr, mode)
                if mode == "XB":
                    busy[r.key] = k
                rb = None
                if q is not None:
                    dm = max(d, RH.MIN_D)
                    rb, _ = RH.trade(q, sg, c[q] * (1 - sg * dm), h, l, c, atr, mode)
                out.append((r.key, mode, sym, int(t[j]), sg, round(float(rr_), 4), None if rb is None else round(float(rb), 4), round(max(d, RH.MIN_D), 4)))
    return out


def main():
    syms = sorted({os.path.basename(f).split("-15m-")[0] for f in glob.glob(os.path.join(HERE, "cache_15m_vision", "*.csv"))})
    if len(sys.argv) > 1:
        syms = syms[: int(sys.argv[1])]
    with Pool(max(2, os.cpu_count() - 1)) as pl:
        res = pl.map(run_sym, syms, chunksize=1)
    rows = [x for r in res for x in r]
    reg = RH.btc_regime()
    rep = {"symbols": len(syms), "rows": len(rows), "cells": {}}
    for key in sorted({x[0] for x in rows}):
        for mode in ("XA", "XB"):
            sel = [x for x in rows if x[0] == key and x[1] == mode]
            cell = {"발견2511-2610": RH.stats([x for x in sel if x[3] >= SPLIT]), "검증2411-2510": RH.stats([x for x in sel if x[3] < SPLIT])}
            cell["장세"] = {g: {k: RH.stats([x for x in sel if reg.get(datetime.fromtimestamp(x[3] / 1000, timezone.utc).strftime("%Y-%m")) == g]).get(k) for k in ("n", "expR", "edge")} for g in ("상승", "보합", "하락")}
            rep["cells"][f"{key}/{mode}"] = cell
    json.dump(rep, open(os.path.join(HERE, "rebuild_rules15_2026_12_17.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for k, cell in rep["cells"].items():
        a, b = cell["발견2511-2610"], cell["검증2411-2510"]
        print(f"{k:28s} | 발견 n={a.get('n')} E={a.get('expR')} PF={a.get('pf')} edge={a.get('edge')} | 검증 n={b.get('n')} E={b.get('expR')} PF={b.get('pf')} edge={b.get('edge')} | " + " ".join(f"{g}:{v['expR']}/{v['edge']}" for g, v in cell["장세"].items()))


if __name__ == "__main__":
    main()
