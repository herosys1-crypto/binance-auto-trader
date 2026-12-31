"""LONG 뒤집기 전략(D-290)에 종합 차트 판단을 얹으면 나아지나 (2027-01-01 사장님 「15분 … 1시간 … 1일차트도 모두 분석해서 종합적으로 판단」).

사전등록(Claude가 정함). 684종목 2021~2026-11 의 뒤집기 신호 두 자리 — 일반 SHORT 진입 · 손절 뒤 LONG 진입. 특징 = all_trades_chart_study 의 10개 × (1시간·4시간·1일), 진입 전 마감 봉만.
 (15분봉은 684종목 6년치가 없어 이 시험에서 빠짐 — 실거래 공부 쪽에서 봄.)
 고르기 2021~23: 특징마다 있음−없음 건당 차이 |t|≥2. 확인 2024~26: 같은 부호이고, 그 특징으로 거른 쪽 평균이 거르지 않은 평균보다 +1%p 이상 · 남는 거래 40% 이상이면 「거름 후보」. 우연 기대 개수와 함께 봄."""
import os, sys, importlib.util
import numpy as np
from concurrent.futures import ProcessPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import tier_flip_long_study_2027_01_01 as V
from all_trades_chart_study_2027_01_01 import feats, NAMES
CI = V.CFG.index((1, .15, "익절100", 0))


def grp(b, n):
    k = (b[:, 0] // (n * 3600000)).astype("i8"); u, i = np.unique(k, return_index=True); out = []
    for a, z in zip(i, list(i[1:]) + [len(b)]):
        x = b[a:z]
        if len(x) == n: out.append([x[0, 0], x[0, 1], x[:, 2].max(), x[:, 3].min(), x[-1, 4], x[:, 5].sum(), 0])
    return np.array(out) if out else np.zeros((0, 7))


def job(j):
    X = V.sym(j, CI)
    if not X: return []
    p = np.asarray(np.load(V.P, mmap_mode="r")[:, j], "f8"); out = []
    for _, s, L in X:
        for g, b, e, px, r in L:
            if g not in (0, 4): continue
            i = b // 3600 - V.T0; w = p[max(0, i - 2400):i]; t = (V.T0 + np.arange(max(0, i - 2400), i)) * 3600000.; ok = np.isfinite(w[:, 3]); w, t = w[ok], t[ok]
            if len(w) < 60: continue
            B = np.column_stack([t, w[:, 0], w[:, 1], w[:, 2], w[:, 3], w[:, 4] / w[:, 3], w[:, 4]]); sd = 1 if g == 4 else -1
            out.append([g, b, r] + feats(B[-500:], sd) + feats(grp(B, 4), sd) + feats(grp(B, 24), sd))
    return out


def main():
    with ProcessPoolExecutor(6) as ex: R = np.array([y for x in ex.map(job, range(len(V.J["syms"])), chunksize=8) for y in x])
    lab = [f"{t} {n}" for t in ("1시간", "4시간", "1일") for n in NAMES]
    for nm, g in (("일반 SHORT", 0), ("뒤집은 LONG", 4)):
        X = R[(R[:, 0] == g) & (R[:, 1] >= 1609459200)]; a, b = X[X[:, 1] < 1704067200], X[X[:, 1] >= 1704067200]; print(f"\n## {nm}: 21~23 {len(a)}건 {a[:,2].mean()*100:+.2f}% · 24~26 {len(b)}건 {b[:,2].mean()*100:+.2f}%"); P = []
        for k in range(30):
            q = []
            for z in (a, b): v = z[:, 3 + k]; y, n = z[v == 1, 2], z[v == 0, 2]; q.append(None if min(len(y), len(n)) < 15 else ((y.mean() - n.mean()) / np.sqrt(y.var() / len(y) + n.var() / len(n)), len(y), y.mean() * 100, n.mean() * 100, len(n)))
            if None not in q: P.append((k, *q))
        P.sort(key=lambda z: -abs(z[1][0]))
        for k, x, y in P[:10]:
            s = x[0] > 0; keep = (y[1] if s else y[4]) / (y[1] + y[4]); av = y[2] if s else y[3]; good = abs(x[0]) >= 2 and x[0] * y[0] > 0 and av >= b[:, 2].mean() * 100 + 1 and keep >= .4
            print(f"  {lab[k]:22s} 21~23 있음 {x[2]:+.1f}%({x[1]}) 없음 {x[3]:+.1f}% t{x[0]:+.1f} | 24~26 있음 {y[2]:+.1f}%({y[1]}) 없음 {y[3]:+.1f}%({y[4]}) t{y[0]:+.1f} {'★ 거름 후보' if good else ''}")
        print(f"  본 특징 {len(P)}개 · 21~23 |t|≥2 {sum(abs(p[1][0])>=2 for p in P)}개 · 부호 유지 {sum(p[1][0]*p[2][0]>0 for p in P)}개")


if __name__ == "__main__": main()
