"""새 최고점 사다리: 손절 없이 들고 가며 더하기 (2026-12-28 사장님 「강제청산은 없이 마지막 4단계 2400까지 들어가면 내가 직접관리」).

사전등록(결과 보기 전 커밋). 신호·금액 100/300/1,200/2,400·비용·펀딩·상장폐지·회복 익절은 Fix 600 시험과 같다. 비교 = 손절 25%(지금) vs 손절 없음.
 손절 없음 = 1배 격리라 평균 진입가 +97% 에서 거래소 강제청산(그때까지 든 돈 전부 잃음 · 그 뒤 다음 단계는 규칙대로 계속). 간격 0·25%. 보유 기한은 60일(지금 시험)·없음(=실제 엔진) 둘 다.
보는 값: 순환당 평균(달 묶음 90%)·이김·최악·끝난 단계·강제청산된 순환 비율·보유일·동시 1종목(무작위 300가지) 합과 낙폭(평가손 포함).
「낫다」 = 2020-07~2023 과 2024~2026-11 두 기간 모두 순환당 평균과 1종목 가운데 합이 지금(손절 25·간격 25)보다 크고 2024~ 낙폭 가운데 값이 더 크지 않음.
사장님이 증거금을 더하는 것은 자료로 흉내낼 수 없다 → 4단계까지 든 순환에서 가격이 평균 진입가의 몇 배까지 갔는지로 필요한 추가 증거금만 잰다. ⚠️ 2024~ 는 여러 번 본 자료."""
import concurrent.futures as cf, inspect, json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import newpeak_ladder_study_2026_12_27 as P, newpeak_ladder_wide_study_2026_12_27 as W, newpeak_ladder_gap_study_2026_12_27 as Q
P.GRID = [(.2, "회복", .25, .25), (.2, "회복", .97, .25), (.2, "회복", .97, 0.), (.2, "회복", .971, .25)]   # .971 = 보유 기한 없음
NAME = ["손절25 간격25 (지금)", "손절없음 간격25", "손절없음 간격0", "손절없음 간격25 · 기한없음"]
src = inspect.getsource(W.cycle); new = src.replace("t - last >= 1440", "t - last >= (10**9 if sl == .971 else 1440)"); assert new != src
ns = {"np": np, "FEE": P.FEE}; exec(new, ns); P.cycle = ns["cycle"]


def job(a):
    P.cycle = ns["cycle"]
    return [r for r in P.one(a) if r[1] == "L"]


if __name__ == "__main__":
    J = json.load(open(os.environ["PANEL"] + ".json")); t0 = J["t0"]; by = {}
    with cf.ProcessPoolExecutor(6) as ex:
        for R in ex.map(job, [(j, s, t0) for j, s in enumerate(J["syms"])], chunksize=6):
            for r in R:
                by.setdefault(r[0], []).append(r)
    a, m, z = (P.H(x) - t0 for x in ("2020-07-01", "2024-01-01", "2026-12-01")); K = {}
    for gi in range(len(P.GRID)):
        for lab, u, w in (("20~23", a, m), ("24~26", m, z)):
            g = np.random.default_rng(5); A = [r for r in by[gi] if u <= r[3] < w]; p = np.array([r[5] for r in A]); s = np.array([r[7] for r in A]); mo = np.array([r[3] // 730 for r in A]); ms = [p[mo == k] for k in np.unique(mo)]
            bs = [np.concatenate([ms[i] for i in g.integers(0, len(ms), len(ms))]).mean() for _ in range(1000)]; hold = np.array([r[4] - r[3] for r in A]) / 24
            o = np.array([Q.book1(sorted((A[i][:2] + (int(g.integers(1e9)),) + A[i][3:] for i in np.flatnonzero(g.random(len(A)) < .5)), key=lambda r: (r[3], r[2]))) for _ in range(300)])
            K[gi, lab] = (p.mean(), np.median(o[:, 0]), np.median(o[:, 1])); big = np.array([(p[s == k] < -.5 * sum(P.LAD[:k])).sum() for k in range(1, 5)])
            print(f"{NAME[gi]} {lab} | 순환 {len(p)} 평균 {p.mean():+.1f} [{np.percentile(bs,5):+.1f}~{np.percentile(bs,95):+.1f}] 이김 {np.mean(p>0):.1%} 최악 {p.min():.0f} | 끝난 단계% {[round(float(np.mean(s==k))*100,1) for k in range(1,5)]} | 절반 넘게 잃음 {big.sum()} (단계별 {big.tolist()}) 합 {p[p<-50].sum():.0f} | 보유일 50·90% {np.percentile(hold,[50,90]).round(1).tolist()} | 1종목 합 {np.median(o[:,0]):+.0f} 이익 {np.mean(o[:,0]>0):.0%} 낙폭 50·95% {np.percentile(o[:,1],[50,95]).round().tolist()} {np.median(o[:,2]):.0f}번", flush=True)
            if gi:
                r4 = np.array([r[8] for r in A if r[7] == 4]); print("    4단계 순환", len(r4), "첫 진입가 대비 최고 배수 50·90·최대", np.percentile(r4, [50, 90, 100]).round(1).tolist() if len(r4) else "")
    for gi in range(1, len(P.GRID)):
        print(NAME[gi], "낫다", all(K[gi, l][0] > K[0, l][0] and K[gi, l][1] > K[0, l][1] for l in ("20~23", "24~26")) and K[gi, "24~26"][2] <= K[0, "24~26"][2])
