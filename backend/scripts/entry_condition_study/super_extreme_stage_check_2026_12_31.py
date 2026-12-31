"""초극단(7일 저가 +400% 이상)에 극단(+200~400%)의 범위·규칙을 그대로 적용 (2026-12-31 사장님 「초극단 전략 극단 전략 일반급등 전략 이런씩으로 구분하고싶어」).
고정: 다섯 지표 가운데 60%(극단에서 잰 값) 모두 · LONG 손절 12% 익절 36% 최장 48시간. 참고로 반대(SHORT 같은 폭)도 적음. 채택 기준 = 24~26 평균 > 0 · 하한 > 0 · 상위 5일·5코인 빼도 > 0. 표본이 적으면 판단 보류."""
import concurrent.futures as cf, json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import shrink_stage_study_2026_12_31 as T, pump_crash_extremes_study_2026_12_31 as E
T.BX = os.path.join(E.Q.OUT, "shs_box4.json"); T.D = os.path.join(E.Q.OUT, "shs4")
if __name__ == "__main__":
    os.makedirs(T.D, exist_ok=True); json.dump({"-1_4": json.load(open(os.path.join(E.Q.OUT, "shs_box.json")))["-1_3"]}, open(T.BX, "w"))
    with cf.ProcessPoolExecutor(6) as ex: list(ex.map(T.feat, T.SYM, chunksize=2))
    A = np.concatenate([np.load(os.path.join(T.D, p)) for p in os.listdir(T.D)]); A = A[A[:, 3] >= 1]; A = A[np.argsort(A[:, 4], kind="stable")]
    for x, sg, nm in ((23, 1, "따라가기 LONG"), (11, -1, "반대 SHORT")):
        Z = T.pick(A, x, sg)
        for lab, B in (("21~23", Z[Z[:, 2] < E.Y[3]]), ("24~26", Z[Z[:, 2] >= E.Y[3]])):
            if not len(B): print(nm, lab, "0건"); continue
            _, iv = np.unique(B[:, 2] // 86400, return_inverse=True); s = np.bincount(iv, B[:, 4]); cs = np.bincount(B[:, 0].astype(int), B[:, 4]); m, lo, yy = E.Q.stat(B, np.random.default_rng(1)); f = lambda k: B[k, 4].mean() * 100 if k.any() else float("nan"); print(nm, lab, f"{len(B)}건 {len(np.unique(B[:, 0]))}종목 {m:+.2f}% 하한 {lo:+.2f} 승률 {(B[:, 4] > 0).mean()*100:.0f}% 해마다 {'/'.join(f'{v:+.2f}' for v in yy) if lab == '24~26' else '-'} 5일빼면 {f(~np.isin(iv, np.argsort(-s)[:5])):+.2f} 5코인빼면 {f(~np.isin(B[:, 0], np.argsort(-cs)[:5])):+.2f}")
    print("극단 60% 범위", json.load(open(T.BX))["-1_4"][1])
