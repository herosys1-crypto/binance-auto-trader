"""고른 칸이 「동시 3종목」에서 어떤 종목을 먼저 탔느냐의 운인지: 한도 없는 전체 평균 · 신호를 무작위로 절반 건너뛴 500가지 · 급등폭 큰 순/거래 순서 바꾸기."""
import concurrent.futures as cf, json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import newpeak_ladder_study_2026_12_27 as P, newpeak_ladder_wide_study_2026_12_27 as W
P.GRID = [(.2, "회복", .25, 0)]


def job(a):
    return P.one(a)


if __name__ == "__main__":
    J = json.load(open(os.environ["PANEL"] + ".json")); t0 = J["t0"]; by = {"L": [], "F": []}
    with cf.ProcessPoolExecutor(7) as ex:
        for R in ex.map(job, [(j, s, t0) for j, s in enumerate(J["syms"])], chunksize=6):
            for r in R:
                by[r[1]].append(r)
    a, m, z = (P.H(x) - t0 for x in ("2020-07-01", "2024-01-01", "2026-12-01")); g = np.random.default_rng(7)
    for nm in "LF":
        for lab, u, w in (("고름", a, m), ("확인", m, z)):
            A = [r for r in by[nm] if u <= r[3] < w]; p = np.array([r[5] for r in A]); mo = np.array([r[3] // 730 for r in A]); um = np.unique(mo); ms = [p[mo == k] for k in um]
            bs = [np.concatenate([ms[i] for i in g.integers(0, len(ms), len(ms))]).mean() for _ in range(2000)]
            sums, dds = [], []
            for _ in range(500):
                keep = g.random(len(A)) < .5; q = sorted((A[i][:2] + (int(g.integers(1e9)),) + A[i][3:] for i in np.flatnonzero(keep)), key=lambda r: r[3]); e, d, o = P.book(q, u, w); sums.append(e); dds.append(d)
            print("사다리" if nm == "L" else "1000씩", lab, "| 한도 없이 전체", len(p), "번 건당", round(p.mean(), 2), "90%", np.round(np.percentile(bs, [5, 95]), 1).tolist(), "이김", round(float((p > 0).mean()), 3), "| 이름순(원래)", round(P.book(A, u, w)[0]), "| 무작위 500: 합 5·50·95%", np.round(np.percentile(sums, [5, 50, 95])).tolist(), "이익 비율", round(float(np.mean(np.array(sums) > 0)), 2), "낙폭 중앙", round(float(np.median(dds))))
            if nm == "L":
                y = np.array([str(np.datetime64(int(r[3] + t0), "h"))[:4] for r in A]); print("    해별 건당", {k: (int((y == k).sum()), round(p[y == k].mean(), 1)) for k in np.unique(y)})
