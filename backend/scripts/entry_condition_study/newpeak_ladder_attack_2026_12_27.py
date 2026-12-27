"""고른 칸(급등20·회복 익절·손절25·간격0) 흔들기: 주변 값, 비용 2배. COST2=1 이면 비용 0.2%."""
import concurrent.futures as cf, json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import newpeak_ladder_study_2026_12_27 as P, newpeak_ladder_wide_study_2026_12_27 as W
P.GRID = [(.2, "회복", .25, 0), (.15, "회복", .25, 0), (.25, "회복", .25, 0), (.3, "회복", .25, 0), (.2, "회복", .2, 0), (.2, "회복", .3, 0), (.2, "회복", .35, 0), (.2, "회복", .25, .1), (.2, "회복", .25, .2)]
if os.environ.get("COST2"):
    P.GRID = P.GRID[:1]; W.FEE = 0.002


def job(a):
    return P.one(a)


if __name__ == "__main__":
    J = json.load(open(os.environ["PANEL"] + ".json")); t0 = J["t0"]; by = {}
    with cf.ProcessPoolExecutor(2 if os.environ.get("COST2") else 5) as ex:
        for R in ex.map(job, [(j, s, t0) for j, s in enumerate(J["syms"])], chunksize=6):
            for r in R:
                by.setdefault((r[0], r[1]), []).append(r)
    a, m, z = (P.H(x) - t0 for x in ("2020-07-01", "2024-01-01", "2026-12-01"))
    for gi, g in enumerate(P.GRID):
        o = [P.book(by[(gi, "L")], u, w) for u, w in ((a, m), (m, z))]; al = [r for q in o for r in q[2]]; v = [r[5] for r in al if r[8] >= 3]
        print("비용2배" if os.environ.get("COST2") else "", g, "| 고름 합", round(o[0][0]), "낙폭", round(o[0][1]), "| 확인 합", round(o[1][0]), "낙폭", round(o[1][1]), "| 3배↑", len(v), "이김", sum(i > 0 for i in v), "합", round(sum(v)), "| 보유일 중앙", round(float(np.median([(r[4] - r[3]) / 24 for r in al])), 1))
