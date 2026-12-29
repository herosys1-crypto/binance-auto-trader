"""묶음의 목표 비중을 60일 이상 어긋난 날짜에 적용(돌려 끼우기)했을 때와 비교 — 고르는 힘이 있는지 (2026-12-30). OUTDIR=.. py -3.14"""
import concurrent.futures as cf, os
import numpy as np
import bundle_one_account_study_2026_12_30 as Z
def go(sh):
    q = np.load(os.path.join(os.environ["OUTDIR"], "bundle_T.npz"), allow_pickle=True); D = {k: q[k] for k in ("O", "C", "bar", "cb")}; T = np.zeros(q["T"].shape); out = []
    for k in sh:
        T[180:] = np.roll(q["T"][180:], k, axis=0); s = Z.M.stats(Z.account(T, D, list(q["syms"]), 3000.0)[0], Z.M.A0, 24); out.append((s["cagr"], s["sharpe"], s["dd"]))
    return out
if __name__ == "__main__":
    k = np.random.default_rng(1).integers(60, Z.N - 180 - 60, 240)
    with cf.ProcessPoolExecutor(6) as ex: a = np.array(sum(ex.map(go, np.array_split(k, 6)), [])); b = go([0])[0]
    print("실제", b, "| 무작위 240회 연 중앙", round(float(np.median(a[:, 0])), 3), "95%", round(float(np.percentile(a[:, 0], 95)), 3), "최고", a[:, 0].max(), "| 실제보다 나은 샤프", int((a[:, 1] >= b[1]).sum()), "/ 240")
