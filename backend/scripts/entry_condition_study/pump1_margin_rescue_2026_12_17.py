"""1번(급등 정점 4H) 신호로 증거금 추가 비교 (2026-12-17 사장님 「1번 신호로 증거금 추가 비교 시험해줘」). 연구 전용 — 주문 없음.
자료·청산 걷기는 second_leg_top_study_2026_12_17.py(1시간봉 3묶음 이어 붙임, 2023-01~2026-12, 상폐 포함)를 쓴다.

1번 신호(app/services/pump_flip.py 문서 그대로): 직전 봉 48h 상승 ≥2.0 · 직전 봉 볼밴 폭 ≥1.0 · 직전 3봉 RSI6 최고 ≥80 · 봉 i 음봉·종가 하락 ·
최근 4봉 고가 = 7일(42봉) 최고 · 20일 안(i-120..i-24) 48h ×1.5 앞선 급등 없음 · 12봉 안 MACD 막대 2봉 연속 감소 봉 k 마감 진입 ·
그 전 종가가 7일 고가를 넘으면 취소 · 신호 뒤 10일 쿨다운.
비교(모두 2배 격리 · 첫 증거금 = 100 · 수수료 왕복 0.1% 명목 · 펀딩·청산 수수료 미반영):
  A  1번 기본 청산: 손절 min(고점×1.02, 진입×1.25) · 익절 진입×0.875 · 10일
  M0 손절 없이 청산(평단 ×1.5)까지 · 익절 ×0.875 · 30일
  M1 청산 거리 95% 에서 증거금만 2배(포지션 그대로 → 청산 ×2.0)
  M2 가격이 진입 ×1.20 에 닿으면 2몫 추가(포지션 3배, Claude가 정함) → 청산 근처에서 증거금 2배
  E  지금 실주문 확장과 비슷하게: 손실 ROI −58% 에서 증거금 50% 추가 → 청산 거리만 넓힘 · 익절 ×0.875 · 30일 (Fix 547 근사)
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

DAYS = 30


def sigs1(S):
    o, h, l, c, rs, hist, w = S["o"], S["h"], S["l"], S["c"], S["rsi"], S["hist"], S["w"]
    out, cool = [], -1
    for i in range(140, len(c) - 1):
        if i <= cool:
            continue
        if not (c[i - 1] / c[i - 13] >= 2.0 and (w[i - 1] or 0) >= 1.0 and rs[i - 3:i].max() >= 80):
            continue
        if not (c[i] < o[i] and c[i] < c[i - 1]):
            continue
        hi7 = h[i - 41:i + 1].max()
        if h[i - 3:i + 1].max() < hi7:
            continue
        prior = c[i - 120:i - 24] / c[i - 132:i - 36]
        if (prior >= 1.5).any():
            continue
        k = None
        for j in range(i, min(i + 13, len(c) - 1)):
            if j > i and c[j] > hi7:
                break
            if hist[j] < hist[j - 1] < hist[j - 2]:
                k = j; break
        cool = i + 60
        if k is not None:
            out.append({"i": i, "k": k, "peak": float(h[i - 3:i + 1].max()), "one": True})
    return out


def hold(S, s1, mode):
    k1 = s1["k"]; e1 = float(S["c"][k1]); T1 = int(S["t4"][k1]) + 4 * B.H
    v1, t1 = S["v1"], S["t1"]; j = S["ix1"].get(T1)
    if j is None:
        return None
    units, avg, margin = 1.0, e1, 1.0; rescued = added = False; end = T1 + DAYS * 24 * B.H; x = None
    while j < len(t1) and t1[j] < end:
        op, hi, lo, cl = v1[j]
        if mode == "M2" and not added and hi >= e1 * 1.20:
            px = e1 * 1.20; avg = (avg * units + px * 2) / (units + 2); units += 2; margin += 2; added = True
        liq = avg * (1 + margin / (units * B.LEV))
        if mode in ("M1", "M2") and not rescued and hi >= avg + (liq - avg) * 0.95:
            margin *= 2; rescued = True; liq = avg * (1 + margin / (units * B.LEV))
        if mode == "E" and not rescued and hi >= avg * (1 + 0.58 / B.LEV):
            margin *= 1.5; rescued = True; liq = avg * (1 + margin / (units * B.LEV))
        if hi >= liq:
            return {"why": "청산", "p": -margin * 100, "rescued": rescued, "added": added, "out": int(t1[j]), "T": T1}
        if lo <= avg * 0.875:
            x = avg * 0.875; break
        j += 1
    j = min(j, len(t1) - 1)
    if x is None:
        x = float(v1[j][3])
    p = units * ((avg - x) / avg * B.LEV * 100 - B.FEE * B.LEV)
    return {"why": "익절" if abs(x - avg * 0.875) < 1e-12 else "기한", "p": round(p, 2), "rescued": rescued, "added": added, "out": int(t1[j]), "T": T1}


def stats(v):
    if not v:
        return {"n": 0}
    p = [x["p"] for x in v]; rnd = random.Random(7)
    bs = sorted(float(np.mean([rnd.choice(p) for _ in p])) for _ in range(2000))
    c = pk = dd = 0
    for x in sorted(v, key=lambda y: y["out"]):
        c += x["p"]; pk = max(pk, c); dd = min(dd, c - pk)
    return {"n": len(p), "win": round(100 * sum(x > 0 for x in p) / len(p), 1), "avg": round(float(np.mean(p)), 1), "ci90": [round(bs[100], 1), round(bs[1899], 1)],
            "sum": round(float(sum(p))), "worst": round(min(p)), "청산": sum(x.get("why") == "청산" for x in v), "증거금추가": sum(bool(x.get("rescued")) for x in v),
            "dd": round(dd), "합/최대손실": round(float(sum(p)) / -dd, 2) if dd < 0 else None}


if __name__ == "__main__":
    syms = sorted({os.path.basename(f)[:-5] for d in B.DIRS for f in glob.glob(os.path.join(B.HERE, d, "*.json"))})
    syms = [s for s in syms if s.endswith("USDT") and not s.startswith(("BTC", "ETH"))]
    res = {m: [] for m in ("A", "M0", "M1", "M2", "E")}
    for s in syms:
        S = B.prep(s)
        if not S:
            continue
        for sg in sigs1(S):
            T1 = int(S["t4"][sg["k"]]) + 4 * B.H
            for m in res:
                if res[m] and res[m][-1].get("sym") == s and T1 <= res[m][-1]["out"]:
                    continue
                if m == "A":
                    r = B.simulate(S, sg, -1)
                    r = r and {"why": r["why"], "p": r["roi"], "out": r["out"], "T": r["T"], "rescued": False}
                else:
                    r = hold(S, sg, m)
                if r:
                    r["sym"] = s; r["y"] = B.year(T1); res[m].append(r)
    out = {}
    for m, v in res.items():
        out[m] = {"안 본(2023~24)": stats([x for x in v if x["y"] <= 2024]), "2025~26": stats([x for x in v if x["y"] >= 2025]), "전체": stats(v),
                  "증거금 넣은 거래": stats([x for x in v if x.get("rescued")])}
        print(m, json.dumps(out[m]["전체"], ensure_ascii=False), flush=True)
    json.dump({"made": "2026-12-17", "days": DAYS, "res": out}, open(os.path.join(B.HERE, "pump1_margin_rescue_2026_12_17.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
