"""2차 급등 정점 — 사장님 방식(일부 먼저 진입 → 최대 상승에 처음의 2배 증거금 추가) 시험 (2026-12-17 사장님 「나는 지금 일부 진입하고
최대치 상승에 처음보다 2배 증거금으로 투자를 해왔었어 이것도 참고해서 분석해줘」). 연구 전용 — 주문 없음. 숫자는 Claude가 정함.

자료·신호·진입 봉 규칙은 second_leg_top_study_2026_12_17.py 와 같다. 세 방식을 같은 신호 위에서 비교한다.
  A  한 번에: 첫 신호에 1몫 · 손절 min(고점×1.02, 진입×1.25) · 익절 진입×0.875 · 10일 (그 파일과 같음)
  B  사장님 방식: 첫 신호에 1몫(가벼운 손절 없음) → 10일 안에 더 높은 고점에서 같은 신호가 다시 나면 2몫 추가(평단 = 몫 가중)
       · 추가 전 비상 손절 = 첫 진입×ADD_STOP(가격 +40%) — 「최대치 상승」을 기다리는 여유
       · 추가 뒤 손절 = min(두 번째 고점×1.02, 평단×1.25) · 익절 = 평단×0.875 · 기한 = 마지막 진입 뒤 10일
  C  기다렸다 한 번에: 두 번째 신호(더 높은 고점)가 나야만 1몫 — 첫 신호는 건너뜀
손익은 「첫 진입 증거금 1몫 = 100」 기준 %(B 는 최대 3몫까지 들어가므로 몫당 손익도 함께 적는다). 2배 · 수수료 왕복 0.1%(명목).
"""
from __future__ import annotations

import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import second_leg_top_study_2026_12_17 as B  # noqa: E402

ADD_STOP = 1.40
SETS = [(1.8, 1.3, 75.0), (1.8, 1.5, 75.0), (2.5, 1.3, 75.0)]


def walk(S, T, sl_fn, tp_fn, end, state):
    """1시간봉을 T 부터 걸으며 state(평단·몫)에 대해 손절/익절/기한. 추가 시각(state['add_T'])에 닿으면 몫을 늘린다."""
    v1, t1 = S["v1"], S["t1"]; j = S["ix1"].get(T)
    if j is None:
        return None
    while j < len(t1) and t1[j] < end():
        if state.get("add_T") and t1[j] >= state["add_T"] and not state.get("added"):
            e2 = state["add_e"]; u = state["units"]
            state["avg"] = (state["avg"] * u + e2 * 2) / (u + 2); state["units"] = u + 2; state["added"] = True
        op, hi, lo, cl = v1[j]; sl, tp = sl_fn(), tp_fn()
        if op >= sl:
            return op, "손절(갭)", int(t1[j])
        if hi >= sl:
            return sl, "손절", int(t1[j])
        if lo <= tp:
            return tp, "익절", int(t1[j])
        j += 1
    j = min(j, len(t1) - 1)
    return float(v1[j][3]), ("기한" if t1[j] < end() or True else "기한"), int(t1[j])


def pnl(entries, x):
    """entries = [(가격, 몫)] → 첫 몫 증거금 100 기준 손익 %."""
    return sum(u * ((e - x) / e * B.LEV * 100 - B.FEE * B.LEV) for e, u in entries)


def run(S, sigs):
    out = {"A": [], "B": [], "C": []}
    busyA = busyB = busyC = -1
    for n, s1 in enumerate(sigs):
        later = [s for s in sigs[n + 1:] if s["k"] - s1["k"] <= 60 and s["peak"] > s1["peak"]]
        s2 = later[0] if later else None
        k1 = s1["k"]; e1 = float(S["c"][k1]); T1 = int(S["t4"][k1]) + 4 * B.H
        # A
        if T1 > busyA:
            tr = B.simulate(S, s1, busyA)
            if tr:
                out["A"].append({**tr, "p": tr["roi"], "units": 1}); busyA = tr["out"]
        # B
        if T1 > busyB:
            st = {"avg": e1, "units": 1}
            if s2:
                k2 = s2["k"]; st["add_T"] = int(S["t4"][k2]) + 4 * B.H; st["add_e"] = float(S["c"][k2]); st["peak2"] = s2["peak"]
            end = lambda st=st, T1=T1: (st["add_T"] if st.get("added") else T1) + 10 * 24 * B.H
            sl = lambda st=st, e1=e1: (min(st["peak2"] * 1.02, st["avg"] * 1.25) if st.get("added") else e1 * ADD_STOP)
            tp = lambda st=st: st["avg"] * 0.875
            r = walk(S, T1, sl, tp, end, st)
            if r:
                x, why, tx = r
                ents = [(e1, 1)] + ([(st["add_e"], 2)] if st.get("added") else [])
                p = pnl(ents, x)
                out["B"].append({"sym": S["sym"], "T": T1, "y": B.year(T1), "why": why, "p": round(p, 2), "units": st["units"],
                                 "per_unit": round(p / st["units"], 2), "added": bool(st.get("added")), "out": tx})
                busyB = tx
        # C
        if s2:
            k2 = s2["k"]; T2 = int(S["t4"][k2]) + 4 * B.H
            if T2 > busyC:
                tr = B.simulate(S, s2, busyC)
                if tr:
                    out["C"].append({**tr, "p": tr["roi"], "units": 1}); busyC = tr["out"]
    return out


def stats(v, key="p"):
    if not v:
        return {"n": 0}
    p = [x[key] for x in v]; rnd = np.random.default_rng(7)
    bs = np.sort([rnd.choice(p, len(p)).mean() for _ in range(1000)])
    c = pk = dd = 0
    for x in sorted(v, key=lambda y: y["out"]):
        c += x[key]; pk = max(pk, c); dd = min(dd, c - pk)
    return {"n": len(p), "win": round(100 * sum(x > 0 for x in p) / len(p), 1), "avg": round(float(np.mean(p)), 1), "sum": round(float(sum(p))),
            "worst": round(min(p)), "dd": round(dd), "ci90": [round(float(bs[50]), 1), round(float(bs[949]), 1)]}


if __name__ == "__main__":
    syms = sorted({os.path.basename(f)[:-5] for d in B.DIRS for f in __import__("glob").glob(os.path.join(B.HERE, d, "*.json"))})
    syms = [s for s in syms if s.endswith("USDT") and not s.startswith(("BTC", "ETH"))]
    DATA = [S for S in (B.prep(s) for s in syms) if S]
    print("자료", len(DATA), flush=True)
    res = []
    for t30, r48, rmin in SETS:
        allv = {"A": [], "B": [], "C": []}
        for S in DATA:
            sg = B.signals_all(S, t30, r48, rmin)
            o = run(S, sg)
            for k in allv:
                allv[k] += o[k]
        row = {"t30": t30, "r48": r48, "rsi": rmin}
        for k, v in allv.items():
            row[k] = {"안 본(2023~24)": stats([x for x in v if x["y"] <= 2024]), "2025~26": stats([x for x in v if x["y"] >= 2025])}
        bv = allv["B"]
        row["B_추가됨"] = {"비율%": round(100 * sum(x["added"] for x in bv) / max(len(bv), 1), 1),
                         "추가된 거래": stats([x for x in bv if x["added"]]), "추가 없이 끝남": stats([x for x in bv if not x["added"]]),
                         "몫당": stats(bv, "per_unit")}
        res.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
    json.dump({"made": "2026-12-17", "add_stop": ADD_STOP, "sets": res}, open(os.path.join(B.HERE, "second_leg_scale_study_2026_12_17.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
