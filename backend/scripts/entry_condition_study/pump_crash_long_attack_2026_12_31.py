"""㉯ 학습 상위 1% · 2배 익절의 LONG 만 공격(2026-12-31). 돌린 뒤 눈에 띈 칸이라 탐색이며, 아래를 모두 넘어야 새 자료(2026-12)로 간다(돌리기 전 고정 · Claude가 정함):
 ① 날짜로 묶은 평균(같은 날 = 하나) > 0 이고 90% 하한 > 0 ② 가장 좋은 5일을 빼도 건당 > 0 ③ 계좌 동시 5·10·20종목 모두 수익 > 0, 10종목 낙폭 40% 이하 ④ 해마다 > 0 ⑤ 씨앗 5개 모두 ①이 양수."""
import os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pump_crash_extremes_study_2026_12_31 as E
from sklearn.ensemble import HistGradientBoostingRegressor as H
G = np.load(os.path.join(E.Q.OUT, "pcx_gr.npy")); G = G[G[:, 1] > 0]; T = E.tr(G, 0); F = G[:, 8:].astype("f4"); Y = E.Y


def acct(B, n):
    eq, op, pk, dd = 1., [], 1., 0.
    for x in B:
        op.sort(); 
        while op and op[0][0] <= x[2]: _, g = op.pop(0); eq += g; pk = max(pk, eq); dd = max(dd, 1 - eq / pk)
        if len(op) < n and eq > .05: op.append((x[3], eq / n * x[4]))
    for _, g in sorted(op): eq += g; pk = max(pk, eq); dd = max(dd, 1 - eq / pk)
    return (max(eq, 1e-3) ** (1 / 2.9) - 1) * 100, dd * 100


for seed in range(5):
    rng = np.random.default_rng(seed); out = []
    for y in range(3, 6):
        a = np.where(T[:, 3] < Y[y])[0]; b = np.where((T[:, 2] >= Y[y]) & (T[:, 2] < Y[y + 1]))[0]; f = rng.choice(a, min(len(a), 400000), False); mo = H(max_iter=150, learning_rate=.05, max_leaf_nodes=15, min_samples_leaf=2000, l2_regularization=10, random_state=seed, early_stopping=False).fit(F[f], np.clip(T[f, 4], -.3, .5)); q = mo.predict(F[a[T[a, 2] >= Y[y - 1]]]); out.append(T[b[mo.predict(F[b]) >= np.quantile(q, .99)]])
    B = np.concatenate(out); B = B[np.argsort(B[:, 2], kind="stable")]; fr = {}; k = []
    for i, x in enumerate(B):
        if x[2] >= fr.get(x[0], 0): k.append(i); fr[x[0]] = x[3]
    B = B[k]; d = (B[:, 2] // 86400).astype(int); u, iv = np.unique(d, return_inverse=True); n = np.bincount(iv); s = np.bincount(iv, B[:, 4]); dm = s / n * 100; bt = [rng.choice(dm, len(dm)).mean() for _ in range(2000)]; top = np.argsort(-s)[:5]; r = B[~np.isin(iv, top), 4] * 100
    yr = [dm[(u * 86400 >= Y[y]) & (u * 86400 < Y[y + 1])].mean() for y in range(3, 6)]
    print(f"씨앗 {seed}: {len(B)}건 {B[:, 4].mean()*100:+.2f}% · {len(u)}일 하루평균 {dm.mean():+.2f}%(하한 {np.quantile(bt, .05):+.2f}) 해마다 {'/'.join(f'{v:+.2f}' for v in yr)} · 가장 몰린 날 {n.max()}건 · 상위5일 이익 몫 {s[top].sum()/s.sum()*100:.0f}% 빼면 {r.mean():+.2f}% · 계좌 연/낙폭 " + " ".join(f"{m}종목 {a:+.0f}/{b:.0f}" for m in (5, 10, 20) for a, b in [acct(B, m)]))
