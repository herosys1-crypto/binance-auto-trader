"""누가 맞혔나: 코인 여섯 지표만 / 비트코인만 / 같은 시각 다른 코인보다 나은 것 고르기(장세 몫 제거)."""
from six_indicator_ml_2026_12_15 import *
NC = len(CN) - len(IN); SETS = {"코인 지표만": np.arange(NC), "비트코인만": np.arange(NC, len(CN)), "코인 4h·일봉 여섯 지표만(단계 뺌)": np.arange(19, 57)}
def f2(a):
    li, y, k, rel = a; nm, sid, T, q, X, R, O, ph, px = data(); X = X[:, SETS[k]]; tr = np.where((T < Y0(y)) & (O[:, li] < Y0(y)))[0]; cut = np.quantile(T[tr], .8); fit = tr[O[tr, li] < cut]; va = tr[T[tr] >= cut]; te = np.where((T >= Y0(y)) & (T < Y0(y + 1)))[0]; r = R[:, li]
    u, iv = np.unique(T, return_inverse=True); n = np.bincount(iv); mu = np.bincount(iv, r) / n; ex = r - mu[iv]; L = ((ex if rel else r) > 0).astype(float); fit = fit[n[iv[fit]] >= 10] if rel else fit
    m = GB(n=100, lam=400.).fit(X[fit], L[fit]); pt, pv = m.pred(X[te]), m.pred(X[va]); o = []
    for f in (.10, .03, .01):
        i = solo(te[pt >= np.quantile(pv, 1 - f)], sid, T, O, li); o.append((len(i), 100 * (r[i] > 0).mean() if len(i) else 0, r[i].mean() if len(i) else 0, ex[i].mean() if len(i) else 0))
    return li, y, k, rel, auc((ex[te] > 0) if rel else L[te], pt), o
if __name__ == "__main__":
    J = [(li, y, k, rel) for li in (1, 2, 4) for k in SETS for rel in (False, True) if not (rel and k == "비트코인만") for y in (2024, 2025, 2026)]
    with Pool(8) as P: Z_ = P.map(f2, J, 1)
    for li in (1, 2, 4):
        print("\n###", list(LB)[li])
        for k in SETS:
            for rel in (False, True):
                z = [x for x in Z_ if x[:1] + x[2:4] == (li, k, rel)]
                if z: print(f" {k}{' · 같은 시각 비교로 학습' if rel else ''}: AUC {[round(float(x[4]), 3) for x in z]}"); [print(f"    상위 {f}%: " + " | ".join(f"{x[1]}: {x[5][i][0]}건 승{x[5][i][1]:.0f}% {x[5][i][2]:+.1f} (같은 시각 평균보다 {x[5][i][3]:+.1f})" for x in z)) for i, f in enumerate((10, 3, 1))]
