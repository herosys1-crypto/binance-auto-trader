"""W4(전체 계정 LONG 쏠림의 반대편) 7일 보유가 사전등록 기준을 통과 → 우연·변장인지 깨 보기 (2026-12-30, 결과 보기 전에 기준 고정 · Claude가 정함)
 ① 하루 더 늦게 사도 확인 샤프 ≥ 0.5  ② 옆 설정(표준점수 20·45일, 보유 5·10·14일, 상위 40종목) 전부 비용 뒤 이익
 ③ 최근 1·7·30일 가격 수익률로 설명되는 몫을 뺀 뒤에도 확인 샤프 ≥ 0.4  ④ 이익 상위 5종목을 빼도 이익
 ⑤ 코인 이름표를 섞은 가짜 신호로 같은 절차(21칸→3칸→통과)를 되풀이했을 때 통과가 하나라도 나올 확률 < 10%
 하나라도 못 넘으면 「우연과 구별 안 됨」."""
import sys, warnings; warnings.filterwarnings("ignore")
import numpy as np
from concurrent.futures import ProcessPoolExecutor
import whale_flow_study_2026_12_30 as w
from whale_flow_study_2026_12_30 import *
q = np.load(FILE); X = np.where(q["X"] > 0, q["X"], np.nan); lg = np.log(X); oi, top, al, tk = (lg[:, :, k] for k in range(4)); lc = np.log(C)
YR = [(SP, ix("2025-01-01")), (ix("2025-01-01"), ix("2026-01-01")), (ix("2026-01-01"), Z)]


def show(n, W, c=.001):
    r = -pnl(W, c); r = pnl(-W, c); v = r[SP:Z]; print(f"{n:28s} 고르기 {sh(r[A:SP]):5.2f} 확인 {sh(v):5.2f} 합 {v.sum()*100:+.0f}% 해마다", "/".join(f"{r[a:b].sum()*100:+.0f}" for a, b in YR), flush=True); return r


def resid(f, U):
    P = [np.nan_to_num(chg(lc, k)) for k in (1, 7, 30)]; o = np.full(f.shape, np.nan)
    for i in range(31, N):
        g = np.where(np.isfinite(f[i]) & U[min(i + 1, N - 1)])[0]
        if len(g) < 30: continue
        rk = lambda x: np.argsort(np.argsort(x)) / len(x) - .5            # noqa: E731
        M_ = np.column_stack([np.ones(len(g))] + [rk(p[i, g]) for p in P]); y = rk(f[i, g]); o[i, g] = y - M_ @ np.linalg.lstsq(M_, y, rcond=None)[0]
    return o


def feats():
    tk7 = np.full(tk.shape, np.nan)
    for i in range(6, N): tk7[i] = np.nanmean(tk[i - 6:i + 1], 0)
    d = chg(oi, 7); return [zs(top), chg(top, 7), zs(top - al), zs(al), d, zs(tk7), d * np.sign(chg(lc, 7))]


def placebo(seed):
    rng = np.random.default_rng(seed); U = universe(); p = rng.permutation(m); b = vt(pnl(T, .001)); R = []; core = np.where(U.any(0))[0]; p = np.arange(m); p[core] = rng.permutation(core)
    for k, f in enumerate(feats()):
        f = f[:, p]; med = np.nan
        for h in (1, 3, 7):
            W = book(f, h, U); g = 1 if pnl(W, 0)[A:SP].mean() > 0 else -1; r = pnl(g * W, .001); R.append((sh(r[A:SP]), r, pnl(g * W, .002)))
    R.sort(key=lambda x: -x[0]); n = 0; bp = 0
    for s, r, r2 in R[:3]:
        a = sh(r[SP:Z]) >= .7 and all(r[x:y].sum() > 0 for x, y in YR) and r2[SP:Z].sum() > 0; n += a and s >= .7; bp += a
    return n, bp, max(x[0] for x in R)


if __name__ == "__main__":
    if sys.argv[1] == "a":
        U = universe(); f = zs(al); W = book(f, 7, U); r = show("기본", W)
        g = np.full(f.shape, np.nan); g[1:] = f[:-1]; show("① 하루 늦게", book(g, 7, U))
        for k in (20, 45): show(f"② 표준점수 {k}일", book(zs(al, k) if k >= 25 else np.where(True, (al - np.array([np.nanmean(al[max(0,i-k):i+1],0) for i in range(N)])) / np.array([np.nanstd(al[max(0,i-k):i+1],0)+1e-9 for i in range(N)]), 0), 7, U))
        for h in (5, 10, 14): show(f"② 보유 {h}일", book(f, h, U))
        P = M.daily(); a = M.A0 - P["t0"]; q30 = P["x"]["q30"][a:a + N]; U4 = U.copy()
        for i in range(31, N): x = np.where(U[i], q30[i - 1], -1); U4[i] = False; t = np.argsort(-x)[:40]; U4[i, t[x[t] > 0]] = True
        show("② 상위 40종목", book(f, 7, U4)); show("③ 가격 몫 제거", book(resid(f, U), 7, U))
        nx = np.vstack([O[1:], O[-1:]]); x = np.nan_to_num(np.where(np.isfinite(nx), nx, C) / O - 1); per = (-W * x)[SP:Z].sum(0); t5 = np.argsort(-per)[:5]; print("상위5", [(str(syms[j]), round(per[j] * 100, 1)) for j in t5]); W2 = W.copy(); W2[:, t5] = 0; show("④ 상위 5종목 제외", W2)
        for nm, s in (("SHORT 다리", W > 0), ("LONG 다리", W < 0)): show(nm, np.where(s, W, 0))
    else:
        n0, n1 = int(sys.argv[2]), int(sys.argv[3])
        with ProcessPoolExecutor(8) as ex: R = list(ex.map(placebo, range(n0, n1)))
        print("가짜", len(R), "번 중 통과가 나온 번:", sum(x[0] > 0 for x in R), "· 고르기 샤프 기준 없이:", sum(x[1] > 0 for x in R), "· 가짜의 최고 고르기 샤프 중앙", round(float(np.median([x[2] for x in R])), 2))
