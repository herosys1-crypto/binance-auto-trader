"""급등 3·10·20배 단계(사장님 2027-01-01 새 기준)의 원위치 비율. round_trip_study 와 같은 계산, 저가 창 = 환경변수 WIN(4시간봉 수, 42=7일 · 180=30일). 주문 없음."""
import os, sys
import numpy as np
from concurrent.futures import ProcessPoolExecutor
import wait_and_strike_study_2027_01_01 as W
from big_win_short_funding_lib import fund
TU, TD = (2, 9, 19), (); WIN = int(os.environ.get("WIN", 180)); D90 = 540


def sym(j):
    x = np.asarray(np.load(W.P, mmap_mode="r")[:, j], "f8"); f = np.where(np.isfinite(x[:, 3]))[0]
    if len(f) < 500: return []
    a0 = f[0] // 4 * 4 + 4; tail = len(x) - f[-1] < 48; x = x[a0:f[-1] + 1]; n = len(x) // 4; y = x[:n * 4].reshape(-1, 4, 5); t = W.T0 + (a0 + np.arange(n) * 4) * 3600
    c = y[:, 3, 3]; ff = np.maximum.accumulate(np.where(np.isfinite(c), np.arange(n), 0)); c = c[ff]; o = np.where(np.isfinite(y[:, 0, 0]), y[:, 0, 0], c); h = np.fmax(np.nanmax(y[:, :, 1], 1), c); l = np.fmin(np.nanmin(y[:, :, 2], 1), c); q = np.nan_to_num(y[:, :, 4]).sum(1)
    kf, rf = fund(W.J["syms"][j]); out = []
    for side, tiers in ((-1, TU), (1, TD)):
        for T in tiers:
            free = 0
            for i in range(WIN + 6, n - 2):
                if i < free or q[i - 5:i + 1].sum() < 1e7: continue
                ref = l[i - WIN:i + 1].min() if side < 0 else h[i - 42:i + 1].max(); mv = c[i] / ref - 1 if side < 0 else 1 - c[i] / ref
                if mv < T: continue
                e = o[i + 1]; half = (e + ref) / 2; w = slice(i + 1, n); hit = lambda px: next(iter(np.where((l[w] <= px) if side < 0 else (h[w] >= px))[0]), None)
                bk, hb = hit(ref), hit(half); m = min(n - i - 1, D90 if bk is None or bk > D90 else bk + 1); adv = (h[i + 1:i + 1 + m].max() / e - 1) if side < 0 else (1 - l[i + 1:i + 1 + m].min() / e); free = i + 1 + m
                rs = []
                for tgt in (ref, half):
                    k1 = min(n - 1, i + D90); r = None
                    for k in range(i + 1, k1 + 1):
                        if side < 0 and h[k] >= 1.95 * e: r = -1.; break
                        if (l[k] <= tgt) if side < 0 else (h[k] >= tgt): r = side * (tgt / e - 1); break
                    if r is None: r = side * (c[k] / e - 1)
                    fd = 0.
                    if len(kf): u, v = np.searchsorted(kf, [t[i + 1] // 3600 + 1, t[k] // 3600 + 5]); fd = -side * rf[u:v].sum()
                    rs.append((max(-1.05, r - .002 + (fd if r > -1 else min(0, fd))), int(t[k])))
                out.append((side, T, int(t[i]), W.J["syms"][j], bk, hb, n - i - 1, tail, adv, rs))
    return out


def main():
    with ProcessPoolExecutor(3) as ex: R = [y for x in ex.map(sym, range(len(W.J["syms"])), chunksize=8) for y in x]
    R = [r for r in R if r[2] >= 1609459200]; S1 = 1704067200
    for side, tiers, nm in ((-1, TU, "급등"), (1, TD, "급락")):
        for T in tiers:
            X = [r for r in R if r[0] == side and r[1] == T]; print(f"== {nm} {T+1:.0f}배 · {len(X)}건")
            if not X: continue
            for tag, Y in (("21~23", [r for r in X if r[2] < S1]), ("24~26", [r for r in X if r[2] >= S1])):
                if not Y: continue
                s = []
                for d in (7, 30, 90, 180):
                    b = d * 6; Z = [r for r in Y if r[6] >= b or not r[7]]          # 자료 끝이라 못 보는 것만 제외, 상장폐지는 포함
                    s.append(f"{d}일 원위치 {np.mean([r[4] is not None and r[4] < b for r in Z])*100:3.0f}% 절반 {np.mean([r[5] is not None and r[5] < b for r in Z])*100:3.0f}%")
                a = np.array([r[8] for r in Y]); print(f"  {tag} {len(Y):4d}건 | " + " · ".join(s)); print(f"        거꾸로 더 간 폭 중앙 {np.median(a)*100:.0f}% 상위10% {np.quantile(a,.9)*100:.0f}% · 2배 이상 더 감 {(a>=.95).mean()*100:.0f}% · 상폐로 끊김 {np.mean([not r[7] and r[6]<D90 for r in Y])*100:.0f}%")
                for g, gn in ((0, "원위치 익절"), (1, "절반 익절")):
                    V = [(0, 0, 0, 0, r[2], r[9][g][1], r[3], r[9][g][0]) for r in Y if r[6] >= D90 or not r[7]]
                    if len(V) > 7: print(f"        {gn}: ", W.show(W.stat(V)), f"전액손실 {np.mean([v[7]<=-1 for v in V])*100:.0f}%")


if __name__ == "__main__": main()
