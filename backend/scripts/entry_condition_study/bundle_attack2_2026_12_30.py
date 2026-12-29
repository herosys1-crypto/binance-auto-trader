"""bundle_attack 의 A(자르기)를 날짜마다 새 작업자로 다시 · F 안 쓴 달(2026-12). 실행: OUTDIR=.. py -3.14 bundle_attack2_2026_12_30.py [cut|dec]"""
import concurrent.futures as cf, sys
import numpy as np
import bundle_attack_2026_12_30 as A
Z, M, K = A.Z, A.M, A.K
if __name__ == "__main__":
    end = M.A0 + A.N0
    if sys.argv[1] == "cut":
        with cf.ProcessPoolExecutor(5) as ex: R, H, _, _ = A.build(ex, end, end + 60)      # 자르지 않되 폐지 처리는 자른 쪽과 같게
        T, _ = Z.target(R, H)
        for c in ("2022-05-10", "2024-08-04", "2026-03-10", "2026-10-15"):
            c = M.day(c); q = c - M.A0
            with cf.ProcessPoolExecutor(5) as ex: R1, H1, _, _ = A.build(ex, end, c)
            T1, _ = Z.target(R1, H1); d = np.abs(T1[:q] - T[:q]).max(1); print("자름", np.datetime64(c, "D"), "그날까지 최대 차이", round(float(d.max()), 6), "다른 날", int((d > 1e-6).sum()), "| 그날부터는 다른가", bool(np.abs(T1[q + 2:] - T[q + 2:]).max() > 1e-3), flush=True)
    else:
        e2 = M.day("2026-12-29")
        with cf.ProcessPoolExecutor(5) as ex: R, H, D, S = A.build(ex, e2, None, True)
        T, _ = Z.target(R, H); a = M.day("2026-12-01") - M.A0; print("펀딩 있는 종목 비율(12월)", round(float((D["cb"][a:][np.abs(T[a:]) > 0] > 0).mean()), 3))
        for tag, c, dl in (("기본", .001, 0), ("비용2배", .002, 0), ("하루늦게", .001, 1)):
            E, inf = Z.account(T, D, S, 3000.0, c, dl); x = E[a:]; print("12월", tag, "일수", len(x) - 1, "수익", round(float(x[-1] / x[0] - 1), 4), "낙폭", round(float((1 - x / np.maximum.accumulate(x)).max()), 4))
        print("전체", M.stats(Z.account(T, D, S, 3000.0)[0], M.A0, 24)); r = {n: round(float(np.prod(1 + v[a:-1]) - 1), 4) for n, v in R.items()}; print("로직별 12월(배수 전)", r)
        w = T[-1]; o = np.argsort(-np.abs(w)); print("마지막 날 목표", np.datetime64(e2 - 1, "D"), "종목", int((np.abs(w) > 0.0005).sum()), "총", round(float(np.abs(w).sum()), 2), "순", round(float(w.sum()), 2), [(S[j], round(float(w[j]) * 100, 1)) for j in o[:12]])
        q = np.sort(np.abs(w[w != 0]))[::-1]; print("한 종목 최대 %", round(q[0] * 100, 1))
