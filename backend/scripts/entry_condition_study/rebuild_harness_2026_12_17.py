"""전략 전면 재검정 틀 — 하나의 자료·하나의 청산·R 단위 성적표 (2026-12-17 사장님 「지금까지 모든 자료를 모두 모아서
분석할수 있는 팀을 구성해서 최고의 전략을 찾아줘」 · 기획 docs/spec/STRATEGY_REBUILD_PLAN_2026-12-17.md 3절).
연구 전용 — 주문 없음. 숫자는 모두 Claude가 정함.

자료: 1시간봉 3묶음(cache_1h_vision 2023-01~2024-11 상폐 포함 · cache_1h_old · cache_1h_all ~2026-12).
  발견 = 2025-01-01 이후 · 검증(안 본 자료) = 그 전. 두 시기 부호가 같아야 한다.
4시간봉 = 1시간봉 4개 묶음(마감된 봉만 사용 — 미래 참조 없음). 시장폭 = 그 시각 전 종목 중 1H 종가 > 1H EMA50 비율.
진입 = 신호 봉 종가. 손절폭 d = |진입 − 손절| / 진입, 하한 1.5%(수수료 비중 제한), 전략별 상한 넘으면 진입 안 함.
청산 두 가지:
  XA 고정  : 손절 −1R · 익절 +2.5R 전량 · 48시간 만료(종가)
  XB 분할  : 2.5R 에서 50% 익절 → 나머지는 ATR14×3 트레일링(최고/최저가 기준) · 48시간 만료
  같은 봉에서 손절·익절 둘 다 닿으면 손절 먼저(보수적).
비용: 왕복 0.2%(가격) → R 로 환산해 뺌. 펀딩 미반영.
무작위 대비: 신호마다 같은 종목·같은 달·같은 방향·같은 손절폭으로 무작위 봉 진입 → 같은 청산. edge = 신호 R − 무작위 R.
장세: BTC 그 달 수익률 >+5% 상승 · <−5% 하락 · 나머지 보합.
겹침: 같은 전략·같은 종목은 청산 뒤에만 다시 진입.
"""
from __future__ import annotations

import glob
import json
import os
import random
import sys
from collections import defaultdict
from datetime import datetime, timezone
from multiprocessing import Pool

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
DIRS = ("cache_1h_vision", "cache_1h_old", "cache_1h_all")
H = 3600_000
H4 = 4 * H
SPLIT = int(datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
FEE = 0.002
TP_R = 2.5
HOLD = 48
MIN_D = 0.015
LIQ = 3e6  # 최근 24봉 거래대금 하한 (USDT)


def load(sym):
    rows = {}
    for d in DIRS:
        f = os.path.join(HERE, d, sym + ".json")
        if os.path.exists(f):
            try:
                for r in json.load(open(f)):
                    if len(r) >= 6:
                        rows[int(r[0])] = [float(x) for x in r[1:6]]
            except (ValueError, TypeError):
                pass
    if len(rows) < 24 * 60:
        return None
    t = np.array(sorted(rows), dtype=np.int64)
    return t, np.array([rows[x] for x in t])


def ema(a, n):
    k = 2 / (n + 1)
    out = np.empty(len(a))
    e = a[0]
    for i, x in enumerate(a):
        e = x * k + e * (1 - k)
        out[i] = e
    return out


def roll(a, n, fn):
    out = np.full(len(a), np.nan)
    if len(a) < n:
        return out
    w = np.lib.stride_tricks.sliding_window_view(a, n)
    out[n - 1:] = fn(w, axis=1)
    return out


def symbols():
    s = set()
    for d in DIRS:
        for f in glob.glob(os.path.join(HERE, d, "*.json")):
            s.add(os.path.basename(f)[:-5])
    return sorted(x for x in s if x.endswith("USDT") and x not in ("BTCUSDT", "ETHUSDT"))


# ── 1차: 시장폭 ──────────────────────────────────────────────
def breadth_part(sym):
    z = load(sym)
    if z is None:
        return None
    t, v = z
    c = v[:, 3]
    up = c > ema(c, 50)
    return t[50:], up[50:]


# ── 4시간봉 (마감된 것만) ─────────────────────────────────────
def four_hour(t, o, h, l, c):
    b = t // H4
    ub, start, cnt = np.unique(b, return_index=True, return_counts=True)
    full = cnt == 4
    ub, start = ub[full], start[full]
    c4 = c[start + 3]
    l4 = np.array([l[s:s + 4].min() for s in start])
    sma = roll(c4, 20, np.mean)
    sd = roll(c4, 20, np.std)
    e20, e50 = ema(c4, 20), ema(c4, 50)
    # 1시간봉 i 마감 때 마감된 마지막 4H 봉 위치
    closed_b = np.where((t + H) % H4 == 0, b, b - 1)
    k = np.searchsorted(ub, closed_b, side="right") - 1
    return dict(ub=ub, c4=c4, l4=l4, lo4=sma - 2 * sd, e20=e20, e50=e50, k=k)


# ── 신호 ─────────────────────────────────────────────────────
def signals(t, o, h, l, c, vol, br, F):
    """(전략, i, 방향, 손절가) 목록. 모든 값은 봉 i 마감까지의 자료만 쓴다."""
    n = len(c)
    out = []
    k = F["k"]
    qv = roll(vol * c, 24, np.sum)
    vm20 = roll(vol, 20, np.mean)
    bbm = roll(c, 20, np.mean); bbs = roll(c, 20, np.std)
    bw = (4 * bbs) / bbm
    # 1H 밴드폭 자기순위(직전 200봉 중 몇 %)
    bwr = np.full(n, np.nan)
    for i in range(220, n):
        w = bw[i - 200:i]
        if np.isfinite(bw[i - 1]):
            bwr[i] = (w < bw[i - 1]).mean()
    breach = F["c4"] < F["lo4"]
    last_b = np.full(len(breach), -10**9)
    lb = -10**9
    for j, x in enumerate(breach):
        if x:
            lb = j
        last_b[j] = lb
    for i in range(60, n - 2):
        if not (qv[i - 1] >= LIQ):
            continue
        ki = k[i]
        if ki < 50:
            continue
        up4 = F["e20"][ki] > F["e50"][ki]
        e = c[i]
        # L1-R: 4H 하단 이탈 뒤 1~7봉 · 1H 직전 3봉 고점 돌파 · 시장폭 ≤ 0.40
        kb = last_b[ki]
        if 0 <= ki - kb <= 6 and c[i] > h[i - 3:i].max():
            b = br.get(int(t[i]))
            if b is not None and b <= 0.40:
                s0 = np.searchsorted(t, F["ub"][kb] * H4)
                out.append(("L1R", i, 1, l[s0:i + 1].min() * 0.997, 0.04))
        # S4-R: 4H 하락 배열 · 12시간 고점이 그 앞 36시간 저점보다 +12% · 음봉이 직전 저가 아래 마감
        if not up4 and c[i] < o[i] and c[i] < l[i - 1]:
            hi12 = h[i - 12:i + 1].max(); lo36 = l[i - 48:i - 12].min()
            if hi12 >= lo36 * 1.12:
                out.append(("S4R", i, -1, hi12 * 1.01, 0.06))
        # SQZ-T: 밴드폭 하위 20% 압축 · 24봉 박스 종가 돌파 · 4H 배열 방향
        if np.isfinite(bwr[i]) and bwr[i] <= 0.20:
            bh, bl = h[i - 24:i].max(), l[i - 24:i].min()
            if up4 and c[i] > bh:
                out.append(("SQZ", i, 1, bl * 0.998, 0.03))
            elif not up4 and c[i] < bl:
                out.append(("SQZ", i, -1, bh * 1.002, 0.03))
        # DEEP-L: 24h 안 +5% 랠리 고점에서 −5~10% 조정 · 거래량 ≥1.5배 · 양봉 · 4H 상승 배열
        if up4 and c[i] > o[i] and vol[i] >= 1.5 * vm20[i - 1]:
            pk_i = i - 24 + int(np.argmax(h[i - 24:i]))
            pk = h[pk_i]; base = l[max(0, pk_i - 24):pk_i + 1].min()
            if pk >= base * 1.05 and 0.90 <= c[i] / pk <= 0.95:
                out.append(("DEEPL", i, 1, l[pk_i:i + 1].min() * 0.995, 0.04))
    return out


def trade(i, side, stop, h, l, c, atr, mode):
    """R 단위 결과(수수료 반영)와 청산 봉 위치."""
    e = c[i]
    d = max(abs(e - stop) / e, MIN_D)
    sl = e * (1 - side * d)
    tp = e * (1 + side * TP_R * d)
    end = min(i + HOLD, len(c) - 1)
    half = False; best = e; realized = 0.0
    for j in range(i + 1, end + 1):
        hit_sl = (l[j] <= sl) if side > 0 else (h[j] >= sl)
        if hit_sl:
            r = side * (sl - e) / e / d
            return (realized + (0.5 if half else 1.0) * r) - FEE / d, j
        if not half:
            hit_tp = (h[j] >= tp) if side > 0 else (l[j] <= tp)
            if hit_tp:
                if mode == "XA":
                    return TP_R - FEE / d, j
                half = True; realized = 0.5 * TP_R
                sl = e  # 남은 절반은 본전 아래로는 안 감
        if half:
            best = max(best, h[j]) if side > 0 else min(best, l[j])
            trail = best - side * 3 * atr[j]
            sl = max(sl, trail) if side > 0 else min(sl, trail)
    r = side * (c[end] - e) / e / d
    return (realized + (0.5 if half else 1.0) * r) - FEE / d, end


_BR = None


def _init(br):
    global _BR
    _BR = br


def run_sym(sym):
    z = load(sym)
    if z is None:
        return []
    t, v = z
    o, h, l, c, vol = v.T
    F = four_hour(t, o, h, l, c)
    tr = np.maximum(h[1:], c[:-1]) - np.minimum(l[1:], c[:-1])
    atr = np.r_[np.nan, roll(tr, 14, np.mean)]
    atr = np.where(np.isfinite(atr), atr, (h - l))
    sig = signals(t, o, h, l, c, vol, _BR, F)
    rng = random.Random(hash(sym) & 0xFFFF)
    mon = (t // (30 * 24 * H))
    out = []
    for mode in ("XA", "XB"):
        busy = defaultdict(lambda: -1)
        for name, i, side, stop, cap in sig:
            d = abs(c[i] - stop) / c[i]
            if not (0 < d <= cap) or (side > 0 and stop >= c[i]) or (side < 0 and stop <= c[i]):
                continue
            if i <= busy[name]:
                continue
            r, j = trade(i, side, stop, h, l, c, atr, mode)
            busy[name] = j
            # 무작위: 같은 달·같은 방향·같은 손절폭
            same = np.where((mon == mon[i]) & (np.arange(len(c)) < len(c) - HOLD - 1) & (np.arange(len(c)) > 60))[0]
            rr = None
            if len(same):
                q = int(same[rng.randrange(len(same))])
                dd = max(d, MIN_D)
                rr, _ = trade(q, side, c[q] * (1 - side * dd), h, l, c, atr, mode)
            out.append((name, mode, sym, int(t[i]), side, round(float(r), 4),
                        None if rr is None else round(float(rr), 4), round(float(max(d, MIN_D)), 4)))
    return out


def stats(rows):
    r = np.array([x[5] for x in rows])
    if len(r) == 0:
        return {"n": 0}
    rr = np.array([x[6] for x in rows if x[6] is not None])
    w, ls = r[r > 0], r[r <= 0]
    eq = np.cumsum(r[np.argsort([x[3] for x in rows])])
    dd = float((eq - np.maximum.accumulate(np.r_[0, eq])[1:]).min())
    streak = cur = 0
    for x in r[np.argsort([x[3] for x in rows])]:
        cur = cur + 1 if x <= 0 else 0
        streak = max(streak, cur)
    se = r.std(ddof=1) / np.sqrt(len(r)) if len(r) > 1 else 0
    days = len({x[3] // (24 * H) for x in rows})
    span = (max(x[3] for x in rows) - min(x[3] for x in rows)) / (24 * H) + 1
    return {
        "n": len(r), "win": round(float((r > 0).mean()), 3), "expR": round(float(r.mean()), 3),
        "ci90_lo": round(float(r.mean() - 1.645 * se), 3),
        "pf": round(float(w.sum() / -ls.sum()), 2) if ls.sum() < 0 else None,
        "avgW_avgL": round(float(w.mean() / -ls.mean()), 2) if len(w) and ls.mean() < 0 else None,
        "worstR": round(float(r.min()), 2), "max_streak": int(streak), "maxDD_R": round(dd, 1),
        "rand_expR": round(float(rr.mean()), 3) if len(rr) else None,
        "edge": round(float(r.mean() - rr.mean()), 3) if len(rr) else None,
        "per_day": round(len(r) / span, 2), "active_days": days,
    }


def btc_regime():
    z = load("BTCUSDT")
    if z is None:
        return {}
    t, v = z
    c = v[:, 3]
    m = {}
    keys = [datetime.fromtimestamp(x / 1000, timezone.utc).strftime("%Y-%m") for x in t]
    first, last = {}, {}
    for kk, x in zip(keys, c):
        first.setdefault(kk, x); last[kk] = x
    for kk in first:
        ret = last[kk] / first[kk] - 1
        m[kk] = "상승" if ret > 0.05 else ("하락" if ret < -0.05 else "보합")
    return m


def main():
    syms = symbols()
    if len(sys.argv) > 1:
        syms = syms[: int(sys.argv[1])]
    with Pool(max(2, os.cpu_count() - 1)) as p:
        parts = p.map(breadth_part, syms, chunksize=8)
    agg = defaultdict(lambda: [0, 0])
    for z in parts:
        if z is None:
            continue
        for tt, u in zip(*z):
            a = agg[int(tt)]; a[0] += int(u); a[1] += 1
    br = {tt: a[0] / a[1] for tt, a in agg.items() if a[1] >= 30}
    del agg, parts
    with Pool(max(2, os.cpu_count() - 1), initializer=_init, initargs=(br,)) as p:
        res = p.map(run_sym, syms, chunksize=4)
    rows = [x for r in res for x in r]
    reg = btc_regime()
    report = {"symbols": len(syms), "rows": len(rows), "cells": {}}
    for name in ("L1R", "S4R", "SQZ", "DEEPL"):
        for mode in ("XA", "XB"):
            sel = [x for x in rows if x[0] == name and x[1] == mode]
            cell = {}
            for per, f in (("발견25-26", lambda x: x[3] >= SPLIT), ("검증23-24", lambda x: x[3] < SPLIT)):
                cell[per] = stats([x for x in sel if f(x)])
            by = {}
            for g in ("상승", "보합", "하락"):
                s = [x for x in sel if reg.get(datetime.fromtimestamp(x[3] / 1000, timezone.utc).strftime("%Y-%m")) == g]
                st = stats(s)
                by[g] = {k2: st.get(k2) for k2 in ("n", "expR", "edge")}
            cell["장세"] = by
            for side in (1, -1):
                s = [x for x in sel if x[4] == side]
                if s and len(s) != len(sel):
                    cell["LONG" if side > 0 else "SHORT"] = {k2: stats(s).get(k2) for k2 in ("n", "expR", "edge")}
            report["cells"][f"{name}/{mode}"] = cell
    out = os.path.join(HERE, "rebuild_harness_2026_12_17.json")
    json.dump(report, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for kk, cell in report["cells"].items():
        a, b = cell["발견25-26"], cell["검증23-24"]
        print(f"{kk:10s} | 발견 n={a.get('n')} E={a.get('expR')} lo={a.get('ci90_lo')} PF={a.get('pf')} edge={a.get('edge')} 일={a.get('per_day')} "
              f"| 검증 n={b.get('n')} E={b.get('expR')} lo={b.get('ci90_lo')} PF={b.get('pf')} edge={b.get('edge')} | 장세 "
              + " ".join(f"{g}:{v['expR']}/{v['edge']}" for g, v in cell["장세"].items()))


if __name__ == "__main__":
    main()
