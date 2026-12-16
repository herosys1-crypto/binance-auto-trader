"""기획 4단계(진입 늘리기 시험) — 1번(급등 정점) 신호 기준을 완화한 칸들을 만들 때 쓴 자료 + 안 본 자료(2023~2024-12 · 상장폐지)에서 같은 청산으로 비교.
연구 전용(주문 없음). 12/15 pump548_unseen_2026_12_15.py 의 자료·청산(지금 실주문 방식: 지표 8개 약세 확인 · 2배 · 동시 3)을 그대로 쓴다.
칸(기획서 4절): 48시간 상승 2.0 / 1.7 / 1.5 × RSI6 80 / 75 × 볼밴 폭 1.0 / 0.8 = 12칸.
채택 기준(Claude가 정함): 안 본 자료와 쓴 자료 **둘 다** 건당 손익 > 0 이고 지금 기준(2.0·80·1.0)보다 건당이 나쁘지 않으며 합도 크다 → 그림자 갈래 후보. 실주문은 사장님.
실행: py -3.14 pump_relax_grid_2026_12_16.py  (필요: %TEMP%/surgeU.pkl — 12/15 안 본 자료 묶음)
"""
import json, os, sys, time
import numpy as np
import pump548_unseen_2026_12_15 as U5
from pump548_unseen_2026_12_15 import *  # noqa: F401,F403 — 12/15 도구 그대로(DATA·C·prep·entries·okf·go·grp·G·boot·P0)

GRID = [(r, s, w) for r in (2.0, 1.7, 1.5) for s in (80.0, 75.0) for w in (1.0, 0.8)]
KW = dict(lev=2, add=58., amt=500., mode="A", sl=60.)            # 지금 실주문 방식(12/15 와 같음)
GROUPS = ("안 본 것 모두", "만들 때 쓴 시기·종목") + G[:3]


def stats(v):
    p = [x["p"] for x in v]
    if not p:
        return {"n": 0}
    w = [x for x in p if x > 0]
    lo, hi = boot(p)
    c = pk = dd = 0
    for x in sorted(v, key=lambda y: y["out"]):
        c += x["p"]; pk = max(pk, c); dd = min(dd, c - pk)
    return {"n": len(p), "win": round(100 * len(w) / len(p), 1), "sum": round(sum(p)), "avg": round(float(np.mean(p)), 1),
            "worst": round(min(p)), "dd": round(dd), "ci90": [round(lo), round(hi)]}


def split(v):
    out = {}
    for g in GROUPS:
        out[g] = stats([x for x in v if (g == "안 본 것 모두" and grp(x["sym"], x["T"]) != G[3]) or grp(x["sym"], x["T"]) == g])
    return out


if __name__ == "__main__":
    t0 = time.time()
    Ux = inject()
    print("구간", len(DATA["u"]), "종목", len({s.split("@")[0] for s in DATA["u"]}), f"{time.time() - t0:.0f}s", flush=True)
    res = []
    for r, s, w in GRID:
        P = replace(P0, rise48=r, rsi=s, width=w)
        sig = prep(C.sigs(P))
        E1 = entries(sig, okf(-9, "둘다", 4))
        v = go(E1, 3, **KW)
        row = {"rise48": r, "rsi": s, "width": w, "signals": len(sig), "entries": len(E1), "groups": split(v)}
        res.append(row)
        a, b = row["groups"]["안 본 것 모두"], row["groups"]["만들 때 쓴 시기·종목"]
        print(f"48h {r} · RSI {s:.0f} · 폭 {w} | 신호 {len(sig)} 진입 {len(E1)} | 안 본 {a.get('n',0)}건 건당 {a.get('avg','-')} 합 {a.get('sum','-')} 승 {a.get('win','-')}%"
              f" | 쓴 {b.get('n',0)}건 건당 {b.get('avg','-')} 합 {b.get('sum','-')} 승 {b.get('win','-')}% | {time.time() - t0:.0f}s", flush=True)
    base = next(x for x in res if (x["rise48"], x["rsi"], x["width"]) == (2.0, 80.0, 1.0))
    for x in res:
        a, b = x["groups"]["안 본 것 모두"], x["groups"]["만들 때 쓴 시기·종목"]
        ba, bb = base["groups"]["안 본 것 모두"], base["groups"]["만들 때 쓴 시기·종목"]
        x["adopt"] = bool(a.get("n") and b.get("n") and a["avg"] > 0 and b["avg"] > 0
                          and a["avg"] >= ba.get("avg", -1e9) and b["avg"] >= bb.get("avg", -1e9)
                          and a["sum"] > ba.get("sum", -1e9) and b["sum"] > bb.get("sum", -1e9))
    json.dump({"made": "2026-12-16", "kw": KW, "grid": res}, open("pump_relax_grid_2026_12_16.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("채택 후보:", [(x["rise48"], x["rsi"], x["width"]) for x in res if x["adopt"]] or "없음")
