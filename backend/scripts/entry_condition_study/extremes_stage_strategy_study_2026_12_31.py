"""단계로 나눠 단계마다 할 일을 정하는 전략 (2026-12-31 사장님 「몇단계로 분류가 되면 분류를 해서 전략을 만들어줘」).
사전등록(돌리기 전 고정 · Claude가 정함). 자료 = pump_crash_extremes 의 1시간 자리(급등·급락 647종목, 양방향 거래 결과).
 단계: 지표 5(RSI6 — 저극단 ≤12·저 ≤30·가운데·고 ≥70·고극단 ≥88) × 7일 저가 대비 상승 4(<50·50~100·100~200·200%↑) × 7일 고점 대비 하락 4(<15·15~40·40~60·60%↑) = 80칸.
 할 일: 칸마다 LONG/SHORT × 2배 익절/24시간 가운데 그 해 전까지의 자료에서 날짜 묶음 하한이 0보다 큰 것 중 하한이 가장 높은 것, 없으면 쉼. 최소 200건·30일.
 S1 = 90% 하한 · S2 = 95% 하한 이면서 학습에 쓴 모든 해의 평균 > 0. 해마다(2023~26) 앞 자료로만 다시 정함.
 판정(2024~26) = 앞 시험의 다섯 기준 + 상위 5일을 빼도 건당 > 0. 통과해도 새 자료 확인 뒤 가상매매부터. 주문 없음."""
import os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pump_crash_extremes_study_2026_12_31 as E
G = np.load(os.path.join(E.Q.OUT, "pcx_gr.npy")); Y = E.Y; r6, dn, up = G[:, 9], -G[:, 25], G[:, 26]; ok = np.isfinite(dn) & np.isfinite(up); G, r6, dn, up = G[ok], r6[ok], dn[ok], up[ok]
cell = np.digitize(r6, [12.0001, 30.0001, 70, 88]) * 16 + np.digitize(up, [.5, 1, 2]) * 4 + np.digitize(dn, [.15, .4, .6]); TR = [E.tr(G, 0), E.tr(G, 1)]; side = G[:, 1]; day = (G[:, 2] // 86400).astype(int); rng = np.random.default_rng(7)
nm = lambda q: f"RSI {('≤12', '≤30', '30~70', '≥70', '≥88')[q // 16]} · 오름 {('<50', '50~100', '100~200', '200↑')[q // 4 % 4]}% · 내림 {('<15', '15~40', '40~60', '60↑')[q % 4]}%"


def low(T, d, a):
    u, iv = np.unique(d, return_inverse=True)
    if len(T) < 200 or len(u) < 30: return -9
    n = np.bincount(iv); s = np.bincount(iv, T[:, 4]); ix = rng.integers(0, len(u), (400, len(u))); return np.quantile(s[ix].sum(1) / n[ix].sum(1), a) * 100


out = {1: [], 2: []}; last = {}
for y in range(2, 6):
    pol = {1: {}, 2: {}}
    for q in range(80):
        for sg in (-1, 1):
            w = (cell == q) & (side == sg)
            for ex in (0, 1):
                z = w & (TR[ex][:, 3] < Y[y]); T, d = TR[ex][z], day[z]
                for v, a in ((1, .1), (2, .05)):
                    lo = low(T, d, a)
                    if v == 2 and lo > 0 and min((T[(T[:, 2] >= Y[k]) & (T[:, 2] < Y[k + 1]), 4].mean() if ((T[:, 2] >= Y[k]) & (T[:, 2] < Y[k + 1])).any() else -1) for k in range(y)) <= 0: lo = -9
                    if lo > pol[v].get(q, (0,))[0]: pol[v][q] = (lo, sg, ex)
    for v in pol:
        c = []
        for q, (lo, sg, ex) in pol[v].items(): w = (cell == q) & (side == sg) & (G[:, 2] >= Y[y]) & (G[:, 2] < Y[y + 1]); T = TR[ex][w]; out[v].append(T); c.append((T[:, 4].mean() * 100 if len(T) else 0, len(T), q, sg, ex, lo))
        print(f"{2021 + y} S{v}: 고른 칸 {len(c)} · 다음 해 이익 난 칸 {sum(x[0] > 0 for x in c)} · LONG {sum(x[3] > 0 for x in c)} SHORT {sum(x[3] < 0 for x in c)}")
        if v == 1 and y == 5: [print("   ", nm(q), "→", ("SHORT", "LONG")[sg > 0], ("2배", "24시간")[ex], f"과거 하한 {lo:+.2f} → 2026 {m:+.2f}%({n})") for m, n, q, sg, ex, lo in sorted(c, key=lambda x: -x[5])]
base = {s: np.mean([TR[e][(side == s) & (G[:, 2] >= Y[3]), 4].mean() for e in (0, 1)]) * 100 for s in (-1, 1)}
for v in out:
    T = np.concatenate(out[v]); T = T[np.argsort(T[:, 2], kind="stable")]
    if not (T[:, 2] >= Y[3]).any(): print(f"S{v}: 거래 없음"); continue
    E.judge(f"단계 전략 S{v}", T, base); fr = {}; k = []
    for i, x in enumerate(T):
        if x[2] >= fr.get(x[0], 0): k.append(i); fr[x[0]] = x[3]
    B = T[k]; B = B[B[:, 2] >= Y[3]]; u, iv = np.unique(B[:, 2] // 86400, return_inverse=True); s = np.bincount(iv, B[:, 4]); n = np.bincount(iv); print(f"    상위 5일 빼면 {B[~np.isin(iv, np.argsort(-s)[:5]), 4].mean()*100:+.2f}% · 하루 평균 {(s / n).mean()*100:+.2f}% · {len(u)}일 · 가장 몰린 날 {n.max()}건")
