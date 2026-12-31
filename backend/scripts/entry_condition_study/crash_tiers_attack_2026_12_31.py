"""급락 단계(일반 −30~50 · 극단 −50~70 · 초극단 −70%↑)에서 21~23 으로 고른 전략을 급등 극단과 같은 기준으로 확인 (2026-12-31 사장님 「하락도 같은식으로」). 고른 것은 a28a2cd 그대로 — 새로 고르지 않음. 급등 일반(+50~100%)도 같은 표로 적음."""
import json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import shrink_stage_study_2026_12_31 as T, pump_crash_extremes_study_2026_12_31 as E
A = np.load(os.path.join(E.Q.OUT, "shs_all.npy")); BX = json.load(open(T.BX)); Q = E.Q
for nm, e, g, p, x, sg in (("일반 급락", 1, 1, 1, 10, 1), ("극단 급락", 1, 2, 0, 11, 1), ("초극단 급락", 1, 3, 0, 11, 1), ("일반 급등", -1, 1, 1, 4, -1)):
    Z = A[(A[:, 1] == e) & (A[:, 2] == g) & (A[:, 3] >= p)]; Z = T.pick(Z[np.argsort(Z[:, 4], kind="stable")], x, sg); o, B = Z[Z[:, 2] < E.Y[3]], Z[Z[:, 2] >= E.Y[3]]; _, iv = np.unique(B[:, 2] // 86400, return_inverse=True); s = np.bincount(iv, B[:, 4]); cs = np.bincount(B[:, 0].astype(int), B[:, 4]); m, lo, yy = Q.stat(B, np.random.default_rng(1)); f = lambda k: B[k, 4].mean() * 100; d, c = f(~np.isin(iv, np.argsort(-s)[:5])), f(~np.isin(B[:, 0], np.argsort(-cs)[:5])); a5, a = Q.acct(B, 5), Q.acct(B, 10); ok = m > 0 and lo > 0 and min(yy) > 0 and d > 0 and c > 0 and a5[0] > 0 and a[0] > 0 and a[1] <= .4
    print(f"{nm} {('SHORT','LONG')[sg > 0]} 손절{T.R.SL[x // 3]*100:.0f} 익절{T.R.SL[x // 3]*T.R.TP[x % 3]*100:.0f}: 21~23 {o[:, 4].mean()*100:+.2f}({len(o)}) → 24~26 {m:+.2f}({len(B)}) 하한 {lo:+.2f} 해마다 {'/'.join(f'{v:+.2f}' for v in yy)} 승률 {(B[:, 4] > 0).mean()*100:.0f}% 5일빼면 {d:+.2f} 5코인빼면 {c:+.2f} 계좌10 연 {a[0]*100:+.0f}% 낙폭 {a[1]*100:.0f}%", "통과" if ok else "탈락"); lo_, hi_ = BX[f"{e}_{g}"][p]; print("    범위", " · ".join(f"{n} {u:.1f}~{v:.1f}" for n, u, v in zip(("볼밴", "RSI6", "CCI", "막대%", "빠른선%"), lo_, hi_)))
