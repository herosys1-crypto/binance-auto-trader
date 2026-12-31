"""shrink_range 에서 「5개 모두 들어온 것만」(2026-12-31 사장님 「각각의 범위 안에 모두가 들어와야 포지션 진입하는 거야」). 고르기·확인 방법은 그대로: 2021~23 100건 이상 중 하한 1등(방향마다) → 2024~26."""
import concurrent.futures as cf, json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import shrink_range_study_2026_12_31 as R, pump_crash_extremes_study_2026_12_31 as E
if __name__ == "__main__":
    b = json.load(open(R.BX)); nb = len(b["nm"]); L = [q for q in range(nb) if b["nm"][q].startswith("W")]
    with cf.ProcessPoolExecutor(6) as ex: Z = [y for x in ex.map(R.ev, [(q, b["sg"][q]) for q in L]) for y in x]
    A = np.load(os.path.join(E.Q.OUT, "shr_all.npy"), mmap_mode="r"); B1 = E.bases(1); sl = lambda x: f"손절{R.SL[x // 3]*100:.0f}/익절{R.SL[x // 3]*R.TP[x % 3]*100:.0f}"
    for sg in (-1, 1):
        print("##", ("LONG", "SHORT")[sg < 0], "(칸 = 21~23 → 24~26)")
        for q in L:
            if b["sg"][q] == sg: z = [r for r in Z if r[0] == q]; print(b["nm"][q], f"{z[0][3]}→{z[0][6]}건", " | ".join(f"{sl(r[2])} {r[4]:+.2f}→{r[7]:+.2f}" for r in z))
        c = sorted([r for r in Z if r[1] == sg and r[3] >= 100], key=lambda r: -r[5]); r = c[0]; print("1등", b["nm"][r[0]], sl(r[2]), f"21~23 {r[4]:+.2f} 하한 {r[5]:+.2f}"); w = np.where((A[:, 27 + r[0]] > 0) & (A[:, 1] == sg))[0]; Y = np.array(A[w][:, :27]); E.judge("확인", np.c_[Y[:, :3], Y[:, 3 + 2 * r[2]], Y[:, 4 + 2 * r[2]]], B1)
    k = [r for r in Z if r[3] >= 100 and r[6] >= 100]; print("칸", len(k), "21~23 이익", sum(r[4] > 0 for r in k), "24~26 이익", sum(r[7] > 0 for r in k), "둘 다", sum(r[4] > 0 and r[7] > 0 for r in k))
