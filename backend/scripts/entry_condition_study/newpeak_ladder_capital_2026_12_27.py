"""실매매 준비 숫자: 단계별 빈도(전체 순환) · 동시 1·2·3종목일 때 무작위 순서 300가지의 이익 비율·낙폭·연속 손실 · 3,4단계 금액을 낮춘 안. 주문 없음."""
import concurrent.futures as cf, json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import newpeak_ladder_study_2026_12_27 as P, newpeak_ladder_wide_study_2026_12_27 as W
P.GRID = [(.2, "회복", .25, 0)]
SETS = {"100/300/1200/2400": (100, 300, 1200, 2400), "100/300/1200/1200": (100, 300, 1200, 1200), "100/300/600/600": (100, 300, 600, 600), "50/150/600/1200": (50, 150, 600, 1200), "100/300 까지만(3·4단계 1)": (100, 300, 1, 1)}


def job(a):
    out = []
    for nm, N in SETS.items():
        P.LAD, P.FLAT = N, N
        out += [(nm,) + r for r in P.one(a) if r[1] == "L"]
    return out


if __name__ == "__main__":
    J = json.load(open(os.environ["PANEL"] + ".json")); by = {}
    with cf.ProcessPoolExecutor(6) as ex:
        for R in ex.map(job, [(j, s, J["t0"]) for j, s in enumerate(J["syms"])], chunksize=6):
            for r in R:
                by.setdefault(r[0], []).append(r[1:])
    m, z = (P.H(x) - J["t0"] for x in ("2024-01-01", "2026-12-01")); g = np.random.default_rng(3); src = P.book.__code__
    def book(rows, cap):
        act, out = [], []
        for r in rows:
            act = [e for e in act if e > r[3]]
            if len(act) < cap:
                act.append(r[4]); out.append(r)
        e = pk = dd = 0.0
        for r in sorted(out, key=lambda r: r[4]):
            dd = max(dd, pk - (e + r[6])); e += r[5]; pk = max(pk, e); dd = max(dd, pk - e)
        return e, dd, len(out)
    for nm, A in by.items():
        A = [r for r in A if m <= r[3] < z]; p = np.array([r[5] for r in A]); s = np.array([r[7] for r in A])
        print(nm, "| 순환", len(A), "간 단계", {k: f"{np.mean(s == k):.0%}" for k in range(1, 5)}, "건당", round(p.mean(), 1), "최악", round(p.min()))
        for cap in (1, 2, 3):
            o = [book(sorted((A[i][:2] + (int(g.integers(1e9)),) + A[i][3:] for i in np.flatnonzero(g.random(len(A)) < .5)), key=lambda r: r[3]), cap) for _ in range(200)]; e, d, n = (np.array([x[i] for x in o]) for i in range(3))
            print(f"   동시 {cap}: 월 {np.median(n)/35:.1f}번 · 35달 합 5·50·95% {np.percentile(e,[5,50,95]).round()} · 이익 {np.mean(e>0):.0%} · 낙폭 50·95% {np.percentile(d,[50,95]).round()}")
