"""전략 재검정 4차 — 사장님 차트 자료 기반 거래량 폭발 윗꼬리 SHORT (vsw ×15 · 4시간봉 / vsh ×30 · 1시간봉) 를 같은 틀로 (2026-12-17).
판정 = 운영 is_signal 그대로. 진입 = 신호 봉 종가(운영은 다음 봉 시가 — 거의 같음). 손절 = 운영과 같은 신호 봉 고가 × 1.05.
청산 = rebuild_harness XA/XB (2.5R · 48봉 만료) + XL(같은 2.5R 고정 · 만료 10일 = 운영 기한). 무작위 대비·발견/검증 같음.
vsw 는 4시간봉 = 1시간봉 묶음(마감된 봉만). 연구 전용 — 주문 없음.
"""
from __future__ import annotations
import os, random, sys
from datetime import datetime, timezone
from multiprocessing import Pool
import json
import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
import rebuild_harness_2026_12_17 as RH  # noqa: E402
from app.services import vsw, vsh  # noqa: E402
BUF = float(os.environ.get("VSX_BUF", "0.05"))  # 손절 여유 (운영 0.05 · 변형 시험용)
RH.TP_R = float(os.environ.get("VSX_TP", "2.5"))


def bars4(t, v):
    b = t // RH.H4
    ub, st, cnt = np.unique(b, return_index=True, return_counts=True)
    keep = cnt == 4
    out_t, rows = [], []
    for s in st[keep]:
        w = v[s:s + 4]
        out_t.append(int(t[s])); rows.append([w[0, 0], w[:, 1].max(), w[:, 2].min(), w[3, 3], w[:, 4].sum()])
    return np.array(out_t, dtype=np.int64), np.array(rows)


def one(name, mod, t, v):
    o, h, l, c, vol = v.T
    bars = [{"o": a, "h": b, "l": cc, "c": d, "v": e} for a, b, cc, d, e in v]
    rs = vsw.rsi6(list(c))
    tr = np.maximum(h[1:], c[:-1]) - np.minimum(l[1:], c[:-1])
    atr = np.r_[np.nan, RH.roll(tr, 14, np.mean)]; atr = np.where(np.isfinite(atr), atr, h - l)
    mon = t // (30 * 24 * RH.H)
    rng = random.Random(len(c))
    n = len(c); out = []
    hold_long = 240 if name == "VSH" else 60
    busy = {"XA": -1, "XB": -1, "XL": -1}
    for i in range(40, n - 2):
        if not mod.is_signal(bars, i, rs):
            continue
        stop = h[i] * (1 + BUF); d = (stop - c[i]) / c[i]
        if d <= 0 or d > 0.30:
            continue
        same = np.where((mon == mon[i]) & (np.arange(n) < n - hold_long - 1) & (np.arange(n) > 40))[0]
        q = int(same[rng.randrange(len(same))]) if len(same) else None
        for mode in ("XA", "XB", "XL"):
            if i <= busy[mode]:
                continue
            RH.HOLD = hold_long if mode == "XL" else 48
            m2 = "XA" if mode == "XL" else mode
            r, k = RH.trade(i, -1, stop, h, l, c, atr, m2)
            busy[mode] = k
            rb = None
            if q is not None:
                rb, _ = RH.trade(q, -1, c[q] * (1 + max(d, RH.MIN_D)), h, l, c, atr, m2)
            out.append((name, mode, "", int(t[i]), -1, round(float(r), 4), None if rb is None else round(float(rb), 4), round(d, 4)))
    RH.HOLD = 48
    return out


def run_sym(sym):
    z = RH.load(sym)
    if z is None:
        return []
    t, v = z
    out = [x[:2] + (sym,) + x[3:] for x in one("VSH", vsh, t, v)]
    t4, v4 = bars4(t, v)
    if len(t4) > 100:
        out += [x[:2] + (sym,) + x[3:] for x in one("VSW", vsw, t4, v4)]
    return out


def main():
    syms = RH.symbols()
    with Pool(max(2, os.cpu_count() - 1)) as pl:
        res = pl.map(run_sym, syms, chunksize=4)
    rows = [x for r in res for x in r]
    reg = RH.btc_regime()
    rep = {"rows": len(rows), "cells": {}}
    for name in ("VSH", "VSW"):
        for mode in ("XA", "XB", "XL"):
            sel = [x for x in rows if x[0] == name and x[1] == mode]
            cell = {"발견25-26": RH.stats([x for x in sel if x[3] >= RH.SPLIT]), "검증23-24": RH.stats([x for x in sel if x[3] < RH.SPLIT])}
            cell["장세"] = {g: {k: RH.stats([x for x in sel if reg.get(datetime.fromtimestamp(x[3] / 1000, timezone.utc).strftime("%Y-%m")) == g]).get(k) for k in ("n", "expR", "edge")} for g in ("상승", "보합", "하락")}
            rep["cells"][f"{name}/{mode}"] = cell
    json.dump(rep, open(os.path.join(RH.HERE, f"rebuild_vsx_2026_12_17_b{BUF}_t{RH.TP_R}.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for k, cell in rep["cells"].items():
        a, b = cell["발견25-26"], cell["검증23-24"]
        print(f"{k:8s} | 발견 n={a.get('n')} E={a.get('expR')} PF={a.get('pf')} edge={a.get('edge')} 손익비={a.get('avgW_avgL')} | 검증 n={b.get('n')} E={b.get('expR')} PF={b.get('pf')} edge={b.get('edge')} | " + " ".join(f"{g}:{v['expR']}/{v['edge']}" for g, v in cell["장세"].items()))


if __name__ == "__main__":
    main()
