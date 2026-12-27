"""새 최고점 사다리 4차: 다음 단계 = 앞 단계 진입가보다 +20~30% 이상 그리고 새 최고점 (2026-12-27 사장님 「1단계 후 +20% 에서 +30% 이상이고 최고점일때 2단계 진입 다시 2단계 진입후 +20% 에서 +30% 이상 이고 최고점에 3단계 그리고 … 4단계 진입으로 분석해줘」).

사전등록(결과 보기 전 커밋). 신호·금액·비용·펀딩·상장폐지·익절(회복)은 Fix 598 과 같다. 바꾸는 것 = 간격(0 지금 · 10 · 20 · 25 · 30%) × 손절(25% 지금 · 50% = 앞 단계를 들고 가며 더함).
보는 값: 한도 없이 전체 순환당 평균(달 묶음 다시뽑기 90%) · 간 단계 비율 · 최악 · 실주문과 같은 동시 1종목(신호 절반 무작위로 건너뛴 300가지)의 합·이익 비율·낙폭.
「지금보다 낫다」 = 두 기간 모두 순환당 평균과 1종목 가운데 합이 지금(간격 0·손절 25)보다 크고, 2024~ 낙폭 가운데 값이 더 크지 않음. 「수익 확인」 = 두 기간 모두 90% 하한 > 0.
⚠️ 2024~2026-11 은 이미 여러 번 본 자료다. 간격 10%(나쁨)·30%(손절 여러 가지)는 2·3차에서도 봤다."""
import concurrent.futures as cf, itertools, json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import newpeak_ladder_study_2026_12_27 as P, newpeak_ladder_wide_study_2026_12_27 as W
P.GRID = [(.2, "회복", sl, gap) for sl, gap in itertools.product((.25, .5), (0, .1, .2, .25, .3))]


def job(a):
    return [r for r in P.one(a) if r[1] == "L"]


def book1(rows):
    end = -1; o = []
    for r in rows:
        if r[3] >= end:
            end = r[4]; o.append(r)
    e = pk = dd = 0.0
    for r in o:
        dd = max(dd, pk - (e + r[6])); e += r[5]; pk = max(pk, e); dd = max(dd, pk - e)
    return e, dd, len(o)


if __name__ == "__main__":
    J = json.load(open(os.environ["PANEL"] + ".json")); t0 = J["t0"]; by = {}
    with cf.ProcessPoolExecutor(7) as ex:
        for R in ex.map(job, [(j, s, t0) for j, s in enumerate(J["syms"])], chunksize=6):
            for r in R:
                by.setdefault(r[0], []).append(r)
    a, m, z = (P.H(x) - t0 for x in ("2020-07-01", "2024-01-01", "2026-12-01")); K = {}
    for gi, G in enumerate(P.GRID):
        for lab, u, w in (("20~23", a, m), ("24~26", m, z)):
            g = np.random.default_rng(5); A = [r for r in by[gi] if u <= r[3] < w]; p = np.array([r[5] for r in A]); s = np.array([r[7] for r in A]); mo = np.array([r[3] // 730 for r in A]); ms = [p[mo == k] for k in np.unique(mo)]
            bs = [np.concatenate([ms[i] for i in g.integers(0, len(ms), len(ms))]).mean() for _ in range(1500)]
            o = np.array([book1(sorted((A[i][:2] + (int(g.integers(1e9)),) + A[i][3:] for i in np.flatnonzero(g.random(len(A)) < .5)), key=lambda r: (r[3], r[2]))) for _ in range(300)])
            lo, hi = np.percentile(bs, [5, 95]); K[gi, lab] = (p.mean(), np.median(o[:, 0]), np.median(o[:, 1]), lo)
            y = np.array([str(np.datetime64(int(r[3] + t0), "h"))[:4] for r in A])
            print(f"손절{G[2]:.0%} 간격{G[3]:.0%} {lab} | 순환 {len(p)} 건당 {p.mean():+.1f} [{lo:+.1f}~{hi:+.1f}] 이김 {np.mean(p>0):.0%} 최악 {p.min():.0f} | 끝난 단계 {[round(float(np.mean(s == k)) * 100) for k in range(1, 5)]} | 1종목: {np.median(o[:,2]):.0f}번 합 5·50·95% {np.percentile(o[:,0],[5,50,95]).round().tolist()} 이익 {np.mean(o[:,0]>0):.0%} 낙폭 50·95% {np.percentile(o[:,1],[50,95]).round().tolist()} | 단계별 합 {[round(p[s == k].sum()) for k in range(1, 5)]} | 해별 { {str(k): round(float(p[y == k].mean()), 1) for k in np.unique(y)} }")
    for gi, G in enumerate(P.GRID):
        b = [K[0, l] for l in ("20~23", "24~26")]; k = [K[gi, l] for l in ("20~23", "24~26")]
        print("손절%.0f%% 간격%.0f%%" % (G[2] * 100, G[3] * 100), "지금보다 낫다", all(x[0] > q[0] and x[1] > q[1] for x, q in zip(k, b)) and k[1][2] <= b[1][2], "· 수익 확인", all(x[3] > 0 for x in k))
