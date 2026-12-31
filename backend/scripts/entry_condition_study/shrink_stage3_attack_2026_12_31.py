"""상승 200~400% · 다섯 지표 가운데 60% · 따라가기 LONG · 손절 12% 익절 36%(최장 48시간) 공격 (2026-12-31). 아래를 모두 넘으면 가상매매 후보(돌리기 전 고정 · Claude가 정함):
 24·25·26 해마다 > 0 · 월 묶음 90% 하한 > 0 · 상위 5일 빼도 > 0 · 가장 번 코인 5개 빼도 > 0 · 계좌 5·10종목 수익 > 0, 10종목 낙폭 40% 이하 · 12월(이 규칙으로는 처음 보는 자료, 단 비슷한 올라타기 규칙으로 한 번 봄) MAGMA 빼고 > 0."""
import os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import shrink_stage_study_2026_12_31 as T3, pump_crash_extremes_study_2026_12_31 as E
Q = E.Q; A = np.load(os.path.join(Q.OUT, "shs_all.npy")); z = lambda A: T3.pick((lambda Z: Z[np.argsort(Z[:, 4], kind="stable")])(A[(A[:, 1] == -1) & (A[:, 2] == 3) & (A[:, 3] >= 1)]), 23, 1); B = z(A); B = B[B[:, 2] >= E.Y[3]]; rng = np.random.default_rng(1); m, lo, yy = Q.stat(B, rng); u, iv = np.unique(B[:, 2] // 86400, return_inverse=True); s = np.bincount(iv, B[:, 4]); n = np.bincount(iv); cs = np.bincount(B[:, 0].astype(int), B[:, 4]); r = B[:, 4] * 100
print(f"24~26 {len(B)}건 {len(np.unique(B[:, 0]))}종목 {m:+.2f}% 하한 {lo:+.2f} 해마다 {'/'.join(f'{v:+.2f}' for v in yy)} 승률 {(r > 0).mean()*100:.0f}% 중앙 {np.median(r):+.1f} · 5일빼면 {B[~np.isin(iv, np.argsort(-s)[:5]), 4].mean()*100:+.2f} · 5코인빼면 {B[~np.isin(B[:, 0], np.argsort(-cs)[:5]), 4].mean()*100:+.2f} · 하루평균 {(s/n).mean()*100:+.2f} · 최대 하루 {n.max()}건 · 계좌 " + " ".join(f"{k}종목 연 {a[0]*100:+.0f}% 낙폭 {a[1]*100:.0f}%" for k in (3, 5, 10) for a in [Q.acct(B, k)]))
import last_peak_study_2026_12_31 as X
DD = os.path.join(Q.OUT, "dec15"); T0, T1 = 1796083200, 1798588800; T3.D = os.path.join(DD, "g"); os.makedirs(T3.D, exist_ok=True); T3.E.M.C15 = os.path.join(DD, "c"); T3.E.PS.WIN.clear(); T3.E.C60.clear(); T3.E.PS.months = lambda v: ["2026-12"]; out = []
for p in sorted(os.listdir(DD)):
    s_ = p[:-4]
    if not p.endswith(".npz") or not os.path.exists(os.path.join(DD, "c", f"{s_}-2026-12.npy")): continue
    d = np.load(os.path.join(DD, p)); w = d["z"]; t = w[:, 0] / 1000; b4 = t // 14400; v = []
    for b in np.unique(b4):
        i = np.where(b4 == b)[0][-1]
        if i >= 672 and (t[i] + 900) % 14400 == 0 and w[i - 15:i + 1, 2].max() >= 2 * w[i - 671:i + 1, 3].min() and w[i - 95:i + 1, 6].sum() >= 1e7: x = t[i] + 900; v = v[:-1] + [[v[-1][0], x + 7 * 86400]] if v and x <= v[-1][1] else v + [[x, x + 7 * 86400]]
    if not v: continue
    T3.E.PS.WIN[s_] = v; X.fund = lambda s, d=d: (d["ft"], d["fr"])
    if s_ not in E.SY: E.SY.append(s_)
    T3.feat(s_); f = os.path.join(T3.D, s_ + ".npy")
    if os.path.exists(f): out.append(np.load(f))
G = np.concatenate(out); G = G[(G[:, 4] >= T0) & (G[:, 4] < T1)]; C = z(G); mg = E.SY.index("MAGMAUSDT"); cn = sorted(((E.SY[int(j)], round(C[C[:, 0] == j, 4].sum() * 100), int((C[:, 0] == j).sum())) for j in np.unique(C[:, 0])), key=lambda x: -x[1]); print(f"12월 {len(C)}건 {len(cn)}종목 {C[:, 4].mean()*100:+.2f}% · MAGMA 빼면 {C[C[:, 0] != mg, 4].mean()*100:+.2f}% ({(C[:, 0] != mg).sum()}건) 승률 {(C[:, 4] > 0).mean()*100:.0f}% · {cn}")
