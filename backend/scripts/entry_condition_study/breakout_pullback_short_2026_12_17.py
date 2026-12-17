"""1번 첫 진입 개선 후보 — 「직전 고점을 크게 넘는 새 상승 뒤 조정이 나오면 SHORT」 (2026-12-17 사장님 「JELLYJELLY 지금차트에서 한번더 크게
상승하고 조정시점에 포지션 진입할수 있게 모든 지표가 다 맞아야 하는것 보다는 지금보다 더 큰상승이나 이겨서 조정시 진입할 수 있는 로직」).
지표 합의(RSI·MACD·지표 8개) 없이 가격만 본다. 연구 전용 — 주문 없음. 숫자는 모두 Claude가 정함.

자료: second_leg_top_study_2026_12_17.py 와 같은 1시간봉(2023-01~2026-12, 상폐 포함 · 2023~24 = 1번을 만들 때 안 본 자료).
신호(1시간봉):
  직전 고점 = 30일 전 ~ 3일 전(720~72봉) 최고가 · 30일 최저 대비 직전 고점이 ×T30 이상(이미 오른 코인)
  새 상승 = 최근 72봉 최고가 P ≥ 직전 고점 × (1 + X)            (「지금보다 더 큰 상승」)
  조정   = P 뒤 종가가 P × (1 − Y) 이하로 처음 내려온 봉 마감에 진입 (P 가 72봉 안일 때만)
청산(2배 · 왕복 0.1% 명목 · 펀딩 미반영):
  S 좁게: 손절 P × 1.03 · 익절 진입 × 0.875 · 10일
  W 넓게: 손절 없이 청산(진입 ×1.5)까지 · 익절 진입 × 0.875 · 30일
한 종목 한 포지션 · 신호 뒤 10일 쿨다운. 비교 기준: 같은 시기 1번(A, 197건 건당 +1.1 — pump1_margin_rescue_2026_12_17).
"""
from __future__ import annotations

import glob
import json
import os
import random
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import second_leg_top_study_2026_12_17 as B  # noqa: E402

GRID = [(t30, x, y) for t30 in (1.5, 2.0) for x in (0.2, 0.4) for y in (0.08, 0.15)]


def roll(S):
    """구간 최고·최저를 미리(속도) — P=최근 73봉 최고 · prev=720~72봉 전 최고 · lo30=직전 720봉 최저."""
    if "rP" not in S:
        import pandas as pd
        h = pd.Series(S["v1"][:, 1]); l = pd.Series(S["v1"][:, 2])
        S["rP"] = h.rolling(73).max().to_numpy()
        S["rprev"] = h.shift(73).rolling(648).max().to_numpy()
        S["rlo"] = l.shift(1).rolling(720).min().to_numpy()
    return S["rP"], S["rprev"], S["rlo"]


def sigs(S, t30, X, Y):
    v1, t1 = S["v1"], S["t1"]; h = v1[:, 1]; c = v1[:, 3]
    rP, rprev, rlo = roll(S)
    with np.errstate(invalid="ignore", divide="ignore"):
        cand = np.where((rprev / rlo >= t30) & (rP >= rprev * (1 + X)) & (c <= rP * (1 - Y)))[0]
    out, cool = [], -1
    for i in cand:
        i = int(i)
        if i < 720 or i <= cool or i >= len(c) - 1:
            continue
        w = h[i - 72:i + 1]; P = float(rP[i])
        p_at = i - 72 + int(np.argmax(w))
        if p_at == i:
            continue
        if (c[p_at:i] <= P * (1 - Y)).any():      # 처음 내려온 봉만
            continue
        out.append({"i": i, "P": float(P)})
        cool = i + 240
    return out


def sim(S, sg, wide):
    v1, t1 = S["v1"], S["t1"]; i = sg["i"]; e = float(v1[i, 3]); P = sg["P"]
    sl = e * 1.5 if wide else P * 1.03; tp = e * 0.875; end = int(t1[i]) + (30 if wide else 10) * 24 * B.H
    j = i + 1; x = None; why = "기한"
    while j < len(t1) and t1[j] < end:
        op, hi, lo, cl = v1[j]
        if op >= sl:
            x, why = op, "손절(갭)" if not wide else "청산"; break
        if hi >= sl:
            x, why = sl, "손절" if not wide else "청산"; break
        if lo <= tp:
            x, why = tp, "익절"; break
        j += 1
    j = min(j, len(t1) - 1)
    if x is None:
        x = float(v1[j, 3])
    p = -100.0 if why == "청산" else (e - x) / e * B.LEV * 100 - B.FEE * B.LEV
    return {"sym": S["sym"], "y": B.year(int(t1[i])), "p": round(p, 2), "why": why, "out": int(t1[j])}


def stats(v):
    if not v:
        return {"n": 0}
    p = [x["p"] for x in v]; rnd = random.Random(7)
    bs = sorted(float(np.mean([rnd.choice(p) for _ in p])) for _ in range(1000))
    c = pk = dd = 0
    for x in sorted(v, key=lambda y: y["out"]):
        c += x["p"]; pk = max(pk, c); dd = min(dd, c - pk)
    return {"n": len(p), "win": round(100 * sum(x > 0 for x in p) / len(p), 1), "avg": round(float(np.mean(p)), 1),
            "ci90": [round(bs[50], 1), round(bs[949], 1)], "sum": round(float(sum(p))), "worst": round(min(p)), "dd": round(dd)}


if __name__ == "__main__":
    syms = sorted({os.path.basename(f)[:-5] for d in B.DIRS for f in glob.glob(os.path.join(B.HERE, d, "*.json"))})
    syms = [s for s in syms if s.endswith("USDT") and not s.startswith(("BTC", "ETH"))]
    DATA = [S for S in (B.prep(s) for s in syms) if S]
    print("자료", len(DATA), flush=True)
    res = []
    for t30, X, Y in GRID:
        row = {"t30": t30, "X": X, "Y": Y}
        for wide in (False, True):
            v = []
            for S in DATA:
                busy = -1
                for sg in sigs(S, t30, X, Y):
                    if int(S["t1"][sg["i"]]) <= busy:
                        continue
                    r = sim(S, sg, wide); v.append(r); busy = r["out"]
            key = "W" if wide else "S"
            row[key] = {"안 본(2023~24)": stats([x for x in v if x["y"] <= 2024]), "2025~26": stats([x for x in v if x["y"] >= 2025]), "전체": stats(v)}
        res.append(row)
        for key in ("S", "W"):
            a, b = row[key]["안 본(2023~24)"], row[key]["2025~26"]
            print(f"30일×{t30} 새 상승 +{X:.0%} 조정 −{Y:.0%} [{key}] | 안 본 {a.get('n',0)}건 건당 {a.get('avg','-')} 구간 {a.get('ci90','-')} 승 {a.get('win','-')}%"
                  f" | 25~26 {b.get('n',0)}건 건당 {b.get('avg','-')} 구간 {b.get('ci90','-')} 승 {b.get('win','-')}% 최악 {b.get('worst','-')}", flush=True)
    for x in res:
        for key in ("S", "W"):
            a, b = x[key]["안 본(2023~24)"], x[key]["2025~26"]
            x[key]["adopt"] = bool(a.get("n", 0) >= 30 and b.get("n", 0) >= 30 and a["ci90"][0] > 0 and b["ci90"][0] > 0)
    json.dump({"made": "2026-12-17", "grid": res}, open(os.path.join(B.HERE, "breakout_pullback_short_2026_12_17.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("채택 후보(두 시기 모두 90% 구간 하단 > 0):", [(x["t30"], x["X"], x["Y"], k) for x in res for k in ("S", "W") if x[k]["adopt"]] or "없음")
