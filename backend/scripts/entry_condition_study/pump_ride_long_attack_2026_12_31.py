"""강한 급등에 올라타는 LONG 공격 (2026-12-31). 단계 전략에서 눈에 띈 묶음이라 탐색 — 아래를 모두 넘어야 새 자료(2026-12)로 간다(돌리기 전 고정 · Claude가 정함).
 자리(1시간마다): 7일 저가 대비 +100% 이상 · 7일 고점에서 15% 안 · RSI6 ≥ 70 → LONG. 손절 = 2시간 저점 0.5% 아래, 24시간 뒤 청산. 주변 값 = 오름 75·100·150% × 고점 거리 10·15·20% × RSI 60·70·80, 나가기 24시간/2배.
 기준: 해마다(2021~26) 가운데 다섯 해 이상 이익이고 24·25·26 모두 이익 · 날짜 묶음 90% 하한 > 0 · 상위 5일 빼도 > 0 · 하루를 하나로 센 평균 > 0 · 계좌 5·10종목 수익 > 0, 10종목 낙폭 40% 이하 · 주변 27칸 중 20칸 이상 24~26 에 하한 > 0."""
import os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pump_crash_extremes_study_2026_12_31 as E
G = np.load(os.path.join(E.Q.OUT, "pcx_gr.npy")); G = G[G[:, 1] > 0]; Y = E.Y; r6, dn, up = G[:, 9], -G[:, 25], G[:, 26]; TR = [E.tr(G, 0), E.tr(G, 1)]; rng = np.random.default_rng(3)


def one(T):
    T = T[np.argsort(T[:, 2], kind="stable")]; fr = {}; k = []
    for i, x in enumerate(T):
        if x[2] >= fr.get(x[0], 0): k.append(i); fr[x[0]] = x[3]
    return T[k]


def desc(B):
    u, iv = np.unique(B[:, 2] // 86400, return_inverse=True); n = np.bincount(iv); s = np.bincount(iv, B[:, 4]); ix = rng.integers(0, len(u), (1000, len(u))); return B[:, 4].mean() * 100, np.quantile(s[ix].sum(1) / n[ix].sum(1), .1) * 100, B[~np.isin(iv, np.argsort(-s)[:5]), 4].mean() * 100, (s / n).mean() * 100, n.max(), len(u)


for ex in (1, 0):
    B = one(TR[ex][(up >= 1) & (dn <= .15) & (r6 >= 70)]); print("##", ("2배 익절", "24시간")[ex], len(B), "건 해마다", " ".join(f"{2021+y}:{B[(B[:, 2] >= Y[y]) & (B[:, 2] < Y[y+1]), 4].mean()*100:+.2f}({((B[:, 2] >= Y[y]) & (B[:, 2] < Y[y+1])).sum()})" for y in range(6)))
    for nm, z in (("21~23", B[:, 2] < Y[3]), ("24~26", B[:, 2] >= Y[3])):
        b = B[z]; m, lo, r5, dm, mx, nd = desc(b); r = b[:, 4] * 100; print(f"  {nm}: {m:+.2f}% 하한 {lo:+.2f} 5일빼면 {r5:+.2f} 하루평균 {dm:+.2f} ({nd}일 · 최대 {mx}건) 승률 {(r > 0).mean()*100:.0f}% 이길때 {r[r > 0].mean():+.1f} 질때 {r[r <= 0].mean():+.1f} 중앙 {np.median(r):+.1f} · 계좌 " + " ".join(f"{k}종목 연 {a[0]*100:+.0f}% 낙폭 {a[1]*100:.0f}%" for k in (3, 5, 10) for a in [E.Q.acct(b, k)]))
    c = []
    for a in (.75, 1, 1.5):
        for d in (.1, .15, .2):
            for q in (60, 70, 80): x = one(TR[ex][(up >= a) & (dn <= d) & (r6 >= q)]); f = desc(x[x[:, 2] >= Y[3]]); g = desc(x[x[:, 2] < Y[3]]); c.append((f[0], f[1], f[2], g[0]))
    c = np.array(c); print("  주변 27칸: 24~26 평균>0", (c[:, 0] > 0).sum(), "하한>0", (c[:, 1] > 0).sum(), "5일빼도>0", (c[:, 2] > 0).sum(), "· 21~23 평균>0", (c[:, 3] > 0).sum(), "· 24~26 중앙", round(np.median(c[:, 0]), 2))
