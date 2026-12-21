"""전략 재검정 — 가상매매 30일 상위 3개를 같은 틀로 두 시기 다시 잰다 (2026-12-22, 사장님 「가상 상위 3개 두 시기 다시 검정해줘」).
emapb_short(EMA 눌림 SHORT · 일봉) · bbema_rev_long(볼린저 반전 LONG · 일봉) · fujimoto_l1_rsi(후지모토 1차 RSI 30 재돌파 LONG · 일봉).
운영 판정 함수 그대로 import · 일봉 = 1시간봉 캐시(rebuild_harness 와 같은 3묶음, 상폐 포함)를 UTC 하루로 묶어 만든다.
진입 = 신호 일봉 마감가(그날 마지막 1시간봉 종가) · 청산은 1시간봉으로.
손절 = 모듈이 준 stop(emapb·bbema) · 후지모토는 stop 이 없어 최근 5일 최저가(Claude가 정함).
청산 두 가지(Claude가 정함): H48 = rebuild_harness 와 똑같이 48시간 · D10 = 일봉 전략이라 10일(240시간).
각각 XA(2.5R 전량) · XB(2.5R 절반 + 3ATR 트레일링). 무작위 대비·발견(2025~26)/검증(2023~24) 나누기 = rebuild_harness 와 같음.
연구 전용 — 주문 없음 · 키 없음 · 바이낸스 요청 없음.
"""
from __future__ import annotations
import json, os, random, sys, zlib
from datetime import datetime, timezone
from multiprocessing import Pool
import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
import rebuild_harness_2026_12_17 as RH  # noqa: E402
from app.services import ema_pullback as EP, bb_ema as BE, external_strategies as XS  # noqa: E402

CAP = 0.30          # 손절폭 상한 (일봉이라 1시간봉 0.10 보다 넓게 · Claude가 정함)
FJ_STOP_DAYS = 5
HOLDS = {"H48": 48, "D10": 240}
DAY = 24 * RH.H


def trade(i, side, stop, h, l, c, atr, mode, hold):
    """RH.trade 와 같은 청산 · 보유 시간만 인자."""
    e = c[i]
    d = max(abs(e - stop) / e, RH.MIN_D)
    sl = e * (1 - side * d)
    tp = e * (1 + side * RH.TP_R * d)
    end = min(i + hold, len(c) - 1)
    half = False; best = e; realized = 0.0
    for j in range(i + 1, end + 1):
        if (l[j] <= sl) if side > 0 else (h[j] >= sl):
            r = side * (sl - e) / e / d
            return (realized + (0.5 if half else 1.0) * r) - RH.FEE / d, j
        if not half and ((h[j] >= tp) if side > 0 else (l[j] <= tp)):
            if mode == "XA":
                return RH.TP_R - RH.FEE / d, j
            half = True; realized = 0.5 * RH.TP_R; sl = e
        if half:
            best = max(best, h[j]) if side > 0 else min(best, l[j])
            trail = best - side * 3 * atr[j]
            sl = max(sl, trail) if side > 0 else min(sl, trail)
    r = side * (c[end] - e) / e / d
    return (realized + (0.5 if half else 1.0) * r) - RH.FEE / d, end


def daily(t, h, l, c, vol):
    """UTC 하루 묶음 → (일봉 o 없이 h,l,c,v, 그날 마지막 1시간봉 위치). 20봉 미만인 날은 버림."""
    day = t // DAY
    cut = np.r_[0, np.where(np.diff(day) != 0)[0] + 1, len(t)]
    H, L, C, V, last = [], [], [], [], []
    for a, b in zip(cut[:-1], cut[1:]):
        if b - a < 20:
            continue
        H.append(float(h[a:b].max())); L.append(float(l[a:b].min())); C.append(float(c[b - 1]))
        V.append(float(vol[a:b].sum())); last.append(int(b - 1))
    return H, L, C, V, last


def signals(H, L, C, V):
    """(규칙, 일봉 위치, side, stop) — 운영 함수 그대로."""
    out = []
    n = len(C)
    pe = EP.params_from(None); e = EP.emas(C)
    pb = BE.params_from(None); ib = BE.indicators(C)
    ind = XS.compute(C, H, L)
    lb = int(XS.SETTINGS["fujimoto_div_lookback"][0])
    s_ep, s_be = EP.min_bars(pe), BE.min_bars(pb)
    for j in range(30, n):
        if j >= s_ep:
            ok, d = EP.signal(C, H, L, V, j, "SHORT", pe, e)
            if ok and d.get("stop"):
                out.append(("emapb_short", j, -1, float(d["stop"])))
        if j >= s_be:
            ok, d = BE.reversal_signal(C, H, L, j, "LONG", pb, ib)
            if ok and d.get("stop"):
                out.append(("bbema_rev_long", j, 1, float(d["stop"])))
        try:
            if XS.fujimoto_stages(ind, j, "LONG", div_lookback=lb)[1]:
                out.append(("fujimoto_l1_rsi", j, 1, min(L[j - FJ_STOP_DAYS + 1:j + 1])))
        except Exception:
            pass
    return out


def run_sym(sym):
    z = RH.load(sym)
    if z is None:
        return []
    t, v = z
    o, h, l, c, vol = v.T
    H, L, C, V, last = daily(t, h, l, c, vol)
    if len(C) < 60:
        return []
    qv = RH.roll(vol * c, 24, np.sum)
    tr = np.maximum(h[1:], c[:-1]) - np.minimum(l[1:], c[:-1])
    atr = np.r_[np.nan, RH.roll(tr, 14, np.mean)]
    atr = np.where(np.isfinite(atr), atr, h - l)
    mon = t // (30 * DAY)
    rng = random.Random(zlib.crc32(sym.encode()))
    out = []
    for name, j, sg, stop in signals(H, L, C, V):
        i = last[j]
        if not (qv[i] >= RH.LIQ):
            continue
        dd = abs(c[i] - stop) / c[i]
        if not (0 < dd <= CAP) or sg * (c[i] - stop) <= 0:
            continue
        for hk, hold in HOLDS.items():
            same = np.where((mon == mon[i]) & (np.arange(len(c)) < len(c) - hold - 1) & (np.arange(len(c)) > 60))[0]
            q = int(same[rng.randrange(len(same))]) if len(same) else None
            for mode in ("XA", "XB"):
                r, k = trade(i, sg, stop, h, l, c, atr, mode, hold)
                rr = None
                if q is not None:
                    dm = max(dd, RH.MIN_D)
                    rr, _ = trade(q, sg, c[q] * (1 - sg * dm), h, l, c, atr, mode, hold)
                out.append((name, f"{hk}/{mode}", sym, int(t[i]), sg, round(float(r), 4),
                            None if rr is None else round(float(rr), 4), round(max(dd, RH.MIN_D), 4), int(t[k])))
    return out


def no_overlap(rows):
    """같은 종목·같은 규칙·같은 청산은 앞 거래가 닫힌 뒤에만 (겹침 없음)."""
    rows = sorted(rows, key=lambda x: (x[0], x[1], x[2], x[3]))
    keep, busy = [], {}
    for x in rows:
        key = (x[0], x[1], x[2])
        if x[3] <= busy.get(key, -1):
            continue
        busy[key] = x[8]
        keep.append(x)
    return keep


def main():
    syms = RH.symbols()
    if len(sys.argv) > 1:
        syms = syms[: int(sys.argv[1])]
    with Pool(max(2, os.cpu_count() - 1)) as pl:
        res = pl.map(run_sym, syms, chunksize=4)
    rows = no_overlap([x for r in res for x in r])
    reg = RH.btc_regime()
    ym = lambda x: datetime.fromtimestamp(x[3] / 1000, timezone.utc).strftime("%Y-%m")
    rep = {"symbols": len(syms), "rows": len(rows), "cells": {}}
    for name in ("emapb_short", "bbema_rev_long", "fujimoto_l1_rsi"):
        for ex in ("H48/XA", "H48/XB", "D10/XA", "D10/XB"):
            sel = [x for x in rows if x[0] == name and x[1] == ex]
            if not sel:
                continue
            cell = {"발견25-26": RH.stats([x for x in sel if x[3] >= RH.SPLIT]),
                    "검증23-24": RH.stats([x for x in sel if x[3] < RH.SPLIT]),
                    "최근30일": RH.stats([x for x in sel if x[3] >= max(y[3] for y in sel) - 30 * DAY])}
            cell["장세"] = {g: {k: RH.stats([x for x in sel if reg.get(ym(x)) == g]).get(k) for k in ("n", "expR", "edge")}
                          for g in ("상승", "보합", "하락")}
            yrs = {}
            for x in sel:
                yrs.setdefault(ym(x)[:4], []).append(x)
            cell["연도"] = {y: {k: RH.stats(v).get(k) for k in ("n", "expR", "edge")} for y, v in sorted(yrs.items())}
            rep["cells"][f"{name}/{ex}"] = cell
    # 비트코인 일봉 EMA20 게이트(신호 날 마감까지만 = 미래 안 씀 · Claude가 정함): LONG 은 BTC 종가 > EMA20, SHORT 은 < EMA20.
    #   위 「장세」는 그 달 전체 등락으로 나눈 것이라 미래를 본다 — 실제로 쓸 수 있는 건 이 게이트뿐.
    bz = RH.load("BTCUSDT")
    btc_up = {}
    if bz is not None:
        bt, bv = bz
        _, _, BC, _, blast = daily(bt, bv[:, 1], bv[:, 2], bv[:, 3], bv[:, 4])
        be = RH.ema(np.array(BC), 20)
        for jj, ii in enumerate(blast):
            btc_up[int(bt[ii]) // DAY] = BC[jj] > be[jj]
    rep["gate"] = {}
    for name in ("emapb_short", "bbema_rev_long", "fujimoto_l1_rsi"):
        for ex in ("H48/XB", "D10/XB"):
            sel = [x for x in rows if x[0] == name and x[1] == ex and (x[3] // DAY) in btc_up]
            g_in = [x for x in sel if btc_up[x[3] // DAY] == (x[4] > 0)]
            g_out = [x for x in sel if btc_up[x[3] // DAY] != (x[4] > 0)]
            cell = {}
            for lab, s in (("게이트 안", g_in), ("게이트 밖", g_out)):
                cell[lab] = {"발견25-26": RH.stats([x for x in s if x[3] >= RH.SPLIT]), "검증23-24": RH.stats([x for x in s if x[3] < RH.SPLIT])}
            rep["gate"][f"{name}/{ex}"] = cell
    json.dump(rep, open(os.path.join(RH.HERE, "rebuild_paper_top3_2026_12_22.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for k, cell in rep["gate"].items():
        for lab, pc in cell.items():
            a, b = pc["발견25-26"], pc["검증23-24"]
            print(f"[BTC게이트] {k:22s} {lab} | 발견 n={a.get('n')} E={a.get('expR')} lo={a.get('ci90_lo')} PF={a.get('pf')} edge={a.get('edge')} worst={a.get('worstR')} "
                  f"| 검증 n={b.get('n')} E={b.get('expR')} lo={b.get('ci90_lo')} PF={b.get('pf')} edge={b.get('edge')} worst={b.get('worstR')}")
    for k, cell in rep["cells"].items():
        a, b, z = cell["발견25-26"], cell["검증23-24"], cell["최근30일"]
        print(f"{k:24s} | 발견 n={a.get('n')} E={a.get('expR')} lo={a.get('ci90_lo')} PF={a.get('pf')} edge={a.get('edge')} "
              f"| 검증 n={b.get('n')} E={b.get('expR')} lo={b.get('ci90_lo')} PF={b.get('pf')} edge={b.get('edge')} "
              f"| 30일 n={z.get('n')} E={z.get('expR')} edge={z.get('edge')} | "
              + " ".join(f"{g}:{v['expR']}/{v['edge']}" for g, v in cell["장세"].items())
              + " | " + " ".join(f"{y}:{v['n']}/{v['expR']}/{v['edge']}" for y, v in cell["연도"].items()))


if __name__ == "__main__":
    main()
