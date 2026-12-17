"""증거금만 더 넣어 버티기 vs 포지션을 더 키우기 (2026-12-17 사장님 「2배를 진입하고도 청산에 가까워지면 전체증거금만큼 보증금 추가로
버티기를 통해서 95%이상 승공 … 다시 보증금만 넣으면 항상 성공을 했는 욕심에 추가 포지션진입을 하면서 1-2번 큰 금액을 실패해서 청산」).
연구 전용 — 주문 없음. 신호·진입 봉은 second_leg_top_study_2026_12_17.py 와 같다(30일 ×1.8 · 48h ×1.5 · RSI 75). 숫자는 Claude가 정함.

2배 격리 SHORT 의 청산가 ≈ 평단 × (1 + 증거금/명목) — 처음 2배면 평단 ×1.5, 증거금을 두 배로 하면 ×2.0.
  M1 증거금만: 첫 신호 1몫 → 청산가 95% 거리(평단 ×1.475)에 닿으면 지금 증거금만큼 더(포지션 그대로) → 청산가 평단 ×2.0
  M2 키운 뒤 증거금: 첫 신호 1몫 → 더 높은 고점 신호에 2몫 추가(포지션 3배) → 청산 근처에서 지금 증거금 전부만큼 더 → ×2.0
  M0 증거금도 안 넣음: 첫 신호 1몫 · 청산(평단 ×1.5)까지 버팀
공통: 익절 평단 ×0.875 · 최대 30일 뒤 시장가 · 청산 = 들어간 증거금 전부 손실. 손익은 첫 증거금 1몫 = 100 기준 %.
"""
from __future__ import annotations

import glob
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import second_leg_top_study_2026_12_17 as B  # noqa: E402

SET = (1.8, 1.5, 75.0)
NEAR = 0.95       # 청산가까지 거리의 95% 에 닿으면 증거금 추가
DAYS = 30


def run_one(S, s1, s2, mode):
    k1 = s1["k"]; e1 = float(S["c"][k1]); T1 = int(S["t4"][k1]) + 4 * B.H
    v1, t1 = S["v1"], S["t1"]; j = S["ix1"].get(T1)
    if j is None:
        return None
    units, avg, margin = 1.0, e1, 1.0          # 몫 = 명목/ (첫 몫 명목), 증거금은 첫 증거금 단위
    addT = (int(S["t4"][s2["k"]]) + 4 * B.H, float(S["c"][s2["k"]])) if (mode == "M2" and s2) else None
    rescued = added = False
    end = T1 + DAYS * 24 * B.H
    while j < len(t1) and t1[j] < end:
        if addT and not added and t1[j] >= addT[0]:
            avg = (avg * units + addT[1] * 2) / (units + 2); units += 2; margin += 2; added = True
        liq = avg * (1 + margin / (units * B.LEV))          # 손실이 증거금 전부가 되는 가격
        op, hi, lo, cl = v1[j]
        if mode != "M0" and not rescued and hi >= avg + (liq - avg) * NEAR:
            margin *= 2; rescued = True; liq = avg * (1 + margin / (units * B.LEV))
        if hi >= liq:
            return {"why": "청산", "p": -margin * 100, "units": units, "margin": margin, "rescued": rescued, "added": added, "T": T1, "out": int(t1[j])}
        if lo <= avg * 0.875:
            x = avg * 0.875; break
        j += 1
    else:
        x = float(v1[min(j, len(t1) - 1)][3])
    p = units * ((avg - x) / avg * B.LEV * 100) - units * B.FEE * B.LEV
    return {"why": "익절" if x <= avg * 0.875 + 1e-12 else "기한", "p": round(p, 2), "units": units, "margin": margin, "rescued": rescued,
            "added": added, "T": T1, "out": int(t1[min(j, len(t1) - 1)])}


def stats(v):
    if not v:
        return {"n": 0}
    p = [x["p"] for x in v]
    c = pk = dd = 0
    for x in sorted(v, key=lambda y: y["out"]):
        c += x["p"]; pk = max(pk, c); dd = min(dd, c - pk)
    return {"n": len(p), "win": round(100 * sum(x > 0 for x in p) / len(p), 1), "avg": round(float(np.mean(p)), 1), "sum": round(float(sum(p))),
            "worst": round(min(p)), "청산": sum(x["why"] == "청산" for x in v), "증거금추가": sum(x["rescued"] for x in v), "dd": round(dd)}


if __name__ == "__main__":
    syms = sorted({os.path.basename(f)[:-5] for d in B.DIRS for f in glob.glob(os.path.join(B.HERE, d, "*.json"))})
    syms = [s for s in syms if s.endswith("USDT") and not s.startswith(("BTC", "ETH"))]
    res = {m: [] for m in ("M0", "M1", "M2")}
    for s in syms:
        S = B.prep(s)
        if not S:
            continue
        sig = B.signals_all(S, *SET)
        busy = {m: -1 for m in res}
        for n, s1 in enumerate(sig):
            later = [x for x in sig[n + 1:] if x["k"] - s1["k"] <= 60 and x["peak"] > s1["peak"]]
            s2 = later[0] if later else None
            T1 = int(S["t4"][s1["k"]]) + 4 * B.H
            for m in res:
                if T1 <= busy[m]:
                    continue
                r = run_one(S, s1, s2, m)
                if r:
                    r["y"] = B.year(T1); res[m].append(r); busy[m] = r["out"]
    out = {}
    for m, v in res.items():
        out[m] = {"안 본(2023~24)": stats([x for x in v if x["y"] <= 2024]), "2025~26": stats([x for x in v if x["y"] >= 2025]), "전체": stats(v),
                  "증거금 넣은 거래": stats([x for x in v if x["rescued"]])}
        print(m, json.dumps(out[m], ensure_ascii=False), flush=True)
    json.dump({"made": "2026-12-17", "set": SET, "near": NEAR, "days": DAYS, "res": out},
              open(os.path.join(B.HERE, "second_leg_margin_rescue_2026_12_17.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
