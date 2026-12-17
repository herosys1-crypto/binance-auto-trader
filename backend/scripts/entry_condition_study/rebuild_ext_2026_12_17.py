"""전략 재검정 2차 — 사장님 첨부 전략 중 운영 판정 함수(evaluate)가 있는 3개를 같은 틀로 (2026-12-17).
bb_wave(볼밴 파동 · 원판 15분) · triple_ma(3중 이평 · 원판 15분) · trend_pullback(정상 추세 눌림 · LONG 전용 · 원판 일봉).
운영 함수 그대로 import · 판정 봉 = 1시간봉(원판과 다름 — 같은 자료로 비교하려고) · 손절 = 모듈이 준 stop.
청산·비용·무작위 대비·발견/검증 나누기 = rebuild_harness_2026_12_17 과 같음. 연구 전용 — 주문 없음.
"""
from __future__ import annotations
import json, os, random, sys
from collections import defaultdict
from multiprocessing import Pool
import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
import rebuild_harness_2026_12_17 as RH  # noqa: E402
from app.services import bb_wave, triple_ma, trend_pullback  # noqa: E402

MODS = {"BBWAVE": (bb_wave, ("LONG", "SHORT")), "TRIMA": (triple_ma, ("LONG", "SHORT")), "TRPB": (trend_pullback, ("LONG",))}
CAP = 0.10


def run_sym(sym):
    z = RH.load(sym)
    if z is None:
        return []
    t, v = z
    o, h, l, c, vol = v.T
    bars = [[int(tt), *map(float, r)] for tt, r in zip(t, v)]
    qv = RH.roll(vol * c, 24, np.sum)
    tr = np.maximum(h[1:], c[:-1]) - np.minimum(l[1:], c[:-1])
    atr = np.r_[np.nan, RH.roll(tr, 14, np.mean)]
    atr = np.where(np.isfinite(atr), atr, h - l)
    mon = t // (30 * 24 * RH.H)
    rng = random.Random(hash(sym) & 0xFFFF)
    out = []
    for name, (mod, sides) in MODS.items():
        p = mod.params_from(None)
        mb = mod.min_bars(p)
        cache = {}
        for side in sides:
            sg = 1 if side == "LONG" else -1
            busy = {"XA": -1, "XB": -1}
            for j in range(max(mb, 60), len(c) - 2):
                if not (qv[j - 1] >= RH.LIQ):
                    continue
                if j <= min(busy.values()):
                    continue
                try:
                    ok, d = mod.evaluate(bars, j, side, p, cache)
                except Exception:
                    continue
                if not ok or not d.get("stop"):
                    continue
                stop = float(d["stop"]); dd = abs(c[j] - stop) / c[j]
                if not (0 < dd <= CAP) or sg * (c[j] - stop) <= 0:
                    continue
                same = np.where((mon == mon[j]) & (np.arange(len(c)) < len(c) - RH.HOLD - 1) & (np.arange(len(c)) > 60))[0]
                q = int(same[rng.randrange(len(same))]) if len(same) else None
                for mode in ("XA", "XB"):
                    if j <= busy[mode]:
                        continue
                    r, k = RH.trade(j, sg, stop, h, l, c, atr, mode)
                    busy[mode] = k
                    rr = None
                    if q is not None:
                        dm = max(dd, RH.MIN_D)
                        rr, _ = RH.trade(q, sg, c[q] * (1 - sg * dm), h, l, c, atr, mode)
                    out.append((name, mode, sym, int(t[j]), sg, round(float(r), 4), None if rr is None else round(float(rr), 4), round(max(dd, RH.MIN_D), 4)))
    return out


def main():
    syms = RH.symbols()
    if len(sys.argv) > 1:
        syms = syms[: int(sys.argv[1])]
    with Pool(max(2, os.cpu_count() - 1)) as pl:
        res = pl.map(run_sym, syms, chunksize=4)
    rows = [x for r in res for x in r]
    reg = RH.btc_regime()
    from datetime import datetime, timezone
    rep = {"symbols": len(syms), "rows": len(rows), "cells": {}}
    for name in MODS:
        for sg in (1, -1):
            for mode in ("XA", "XB"):
                sel = [x for x in rows if x[0] == name and x[1] == mode and x[4] == sg]
                if not sel:
                    continue
                cell = {"발견25-26": RH.stats([x for x in sel if x[3] >= RH.SPLIT]), "검증23-24": RH.stats([x for x in sel if x[3] < RH.SPLIT])}
                cell["장세"] = {g: {k: RH.stats([x for x in sel if reg.get(datetime.fromtimestamp(x[3] / 1000, timezone.utc).strftime("%Y-%m")) == g]).get(k) for k in ("n", "expR", "edge")} for g in ("상승", "보합", "하락")}
                rep["cells"][f"{name}_{'L' if sg > 0 else 'S'}/{mode}"] = cell
    json.dump(rep, open(os.path.join(RH.HERE, "rebuild_ext_2026_12_17.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for k, cell in rep["cells"].items():
        a, b = cell["발견25-26"], cell["검증23-24"]
        print(f"{k:12s} | 발견 n={a.get('n')} E={a.get('expR')} PF={a.get('pf')} edge={a.get('edge')} 일={a.get('per_day')} | 검증 n={b.get('n')} E={b.get('expR')} PF={b.get('pf')} edge={b.get('edge')} | " + " ".join(f"{g}:{v['expR']}/{v['edge']}" for g, v in cell["장세"].items()))


if __name__ == "__main__":
    main()
