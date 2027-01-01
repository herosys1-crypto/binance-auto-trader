"""통과한 모양 2개와 「큰 봉 모양과 반대로 간 SHORT 은 나쁘다」를 깨 보기 (2027-01-01).

사전등록(돌리기 전 고정 · Claude가 정함). 확인 기간 2024~26-11. 앞 시험에서 120칸을 봤으므로 더 엄하게.
 P1 = 3배↑ · 4시간봉 「지지선에서 튐」 LONG 72시간.  P2 = 3배↑ · 1시간봉 「상승 삼각형 위로 깸」 LONG 24시간.
 ① 옆 설정 6개(선 길이 40·60봉, 보유 ×2/3·×4/3, 배수 2.5·4): 평균 모두>0, 90% 하한>0 이 4개 이상  ② 한 봉 늦게 진입 평균>0  ③ 비용 0.6% 평균>0  ④ 2024·25·26 해마다>0
 ⑤ 같은 범위 무작위 LONG 과의 차이, 주 묶음 90% 하한>0  → 다섯 모두면 가상매매 후보, 아니면 탈락. 12월 자료는 참고로만.
 F = 무작위 시각 SHORT 을 4시간·1일봉 모양(최근 3봉 신호 합)이 내 편/반대로 나눠 24시간 수익 차이. 두 기간 부호가 같고 확인 기간 주 묶음 90% 하한>0 이면 「SHORT 을 말리는 근거」로 지식에 넣는다. 전체와 3배↑ 따로. 주문 없음."""
import os, json, sys
import numpy as np
from concurrent.futures import ProcessPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from numpy.lib.stride_tricks import sliding_window_view as sw
import chart_shapes_study_2027_01_01 as B
CS, fund, P, J, T0 = B.CS, B.fund, B.P, B.J, B.T0
V = [("기준", 50, 1, 3, 0), ("선 40봉", 40, 1, 3, 0), ("선 60봉", 60, 1, 3, 0), ("보유 짧게", 50, 2 / 3, 3, 0), ("보유 길게", 50, 4 / 3, 3, 0), ("2.5배", 50, 1, 2.5, 0), ("4배", 50, 1, 4, 0), ("한 봉 늦게", 50, 1, 3, 1)]


def job(j):
    x = np.asarray(np.load(P, mmap_mode="r")[:, j], "f8"); f = np.where(np.isfinite(x[:, 3]))[0]; off = -T0 % 24
    if len(f) < 24 * 62: return []
    a0 = max(0, -(-(f[0] - off) // 24) * 24 + off); x = x[a0:f[-1] + 1]; n = len(x) // 24 * 24; x = x[:n]; o, h, l, c, q = x.T; bad = ~np.isfinite(c)
    if not n or bad[0]: return []
    c = c[np.maximum.accumulate(np.where(bad, 0, np.arange(n)))]; o, h, l = (np.where(bad, c, z) for z in (o, h, l)); cq = np.r_[0, np.cumsum(np.nan_to_num(q))]
    mu = np.full(n, np.nan); mu[719:] = sw(h, 168).max(1)[552:] / sw(l, 720).min(1); kf, rf = fund(J["syms"][j]); cf = np.r_[0, np.cumsum(rf)] if len(kf) else None; out = []
    def ret(e, s, hz):
        m = min(e + hz, n) - 1; r = s * (c[m] / o[e] - 1) - .002
        if cf is not None: A, Z = np.searchsorted(kf, [T0 + a0 + e + 1, T0 + a0 + m + 1]); r -= s * (cf[Z] - cf[A])
        return r
    bars = {st: (o[::st].tolist(), h.reshape(-1, st).max(1).tolist(), l.reshape(-1, st).min(1).tolist(), c[st - 1::st].tolist()) for st in (1, 4, 24)}
    def rd(st, i, N=50):
        CS.N = N; O, H, L, C = bars[st]; g = CS.read(O[max(0, i - N):i + 1], H[max(0, i - N):i + 1], L[max(0, i - N):i + 1], C[max(0, i - N):i + 1]); CS.N = 50; return g["signals"] if g else []
    for pid, st, hz, sig in ((1, 4, 72, ("지지선에서 튐", 1)), (2, 1, 24, ("상승 삼각형 위로 깸", 1))):
        free = [0] * len(V); fr = 0
        for i in range(1440 // st, n // st - 2):
            e = (i + 1) * st
            if not mu[e - 1] >= 2.5 or cq[e] - cq[e - 24] < 1e7 or bad[e - 1] or bad[e]: continue
            hit = {N: sig in rd(st, i, N) for N in (50, 40, 60)}
            for k, (_, N, hm, mm, dl) in enumerate(V):
                if hit[N] and mu[e - 1] >= mm and e >= free[k]:
                    z = int(round(hz * hm)); free[k] = e + z; ee = e + dl * st; out.append((pid, k, j, (T0 + a0 + e) * 3600, ret(ee, 1, z)))
            if mu[e - 1] >= 3 and e >= fr and (e * 2654435761 + j * 40503) % 997 < 60: fr = e + hz; out.append((pid, 99, j, (T0 + a0 + e) * 3600, ret(e, 1, hz)))
    fr = 0
    for e in range(1440, n - 25):
        if e < fr or (e * 2654435761 + j * 40503) % 997 >= 20 or cq[e] - cq[e - 24] < 1e7 or bad[e]: continue
        fr = e + 24; y = [float(np.sign(sum(s for k in range(3) for _, s in rd(st, e // st - 1 - k)))) for st in (4, 24)]; out.append((9, mu[e - 1], j, (T0 + a0 + e) * 3600, ret(e, -1, 24), *y))
    return [r + (0., 0.) if len(r) == 5 else r for r in out]


def boot(r, t, rng, r2=None, t2=None, it=3000):
    w = np.r_[t, t2] // 604800 if r2 is not None else t // 604800; u, z = np.unique(w, return_inverse=True); k = len(r); A, N = np.bincount(z[:k], r, len(u)), np.bincount(z[:k], minlength=len(u)); ix = rng.integers(0, len(u), (it, len(u))); m = A[ix].sum(1) / np.maximum(N[ix].sum(1), 1)
    if r2 is not None: A, N = np.bincount(z[k:], r2, len(u)), np.bincount(z[k:], minlength=len(u)); m = m - A[ix].sum(1) / np.maximum(N[ix].sum(1), 1)
    return np.quantile(m, .1)


def main():
    with ProcessPoolExecutor(4) as ex: R = np.array([y for x in ex.map(job, range(len(J["syms"])), chunksize=4) for y in x], "f8")
    rng = np.random.default_rng(7); sp = 1704067200
    if os.environ.get("MODE") == "dec": R = R[R[:, 3] >= 1796083200]; print("12월(참고)")
    else: R = R[(R[:, 3] >= 1609459200) & (R[:, 3] < 1796083200)]
    for pid, nm in ((1, "P1 4시간 지지선에서 튐 LONG"), (2, "P2 1시간 상승 삼각형 위로 깸 LONG")):
        X = R[R[:, 0] == pid]; g = lambda k: (lambda z: (z[:, 4] * 100, z[:, 3], z[:, 2]))(X[(X[:, 1] == k) & (X[:, 3] >= sp)]); print("\n##", nm); q = []
        for k in range(len(V)):
            r, t, s = g(k)
            if not len(r): continue
            lo = boot(r, t, rng) if len(r) > 5 else np.nan; q.append((r.mean(), lo)); print(f"  {V[k][0]:8s} {len(r):5d}건 평균 {r.mean():+.2f}% 하한 {lo:+.2f} 이김 {np.mean(r>0)*100:.0f}% 가운데값 {np.median(r):+.2f}%")
        r, t, s = g(0); rr, rt, _ = g(99); yr = {y: round(r[(t >= a) & (t < b)].mean(), 2) for y, a, b in ((2024, sp, 1735689600), (2025, 1735689600, 1767225600), (2026, 1767225600, 1796083200)) if ((t >= a) & (t < b)).any()}
        if len(rr) < 6 or os.environ.get("MODE") == "dec": print("  무작위", len(rr), round(rr.mean(), 2) if len(rr) else None); continue
        d = boot(r, t, rng, rr, rt); c1 = all(a > 0 for a, _ in q[1:7]) and sum(b > 0 for _, b in q[1:7]) >= 4; T = [c1, q[7][0] > 0, r.mean() - .4 > 0, min(yr.values()) > 0, d > 0]
        print(f"  해마다 {yr} · 무작위 {len(rr)}건 {rr.mean():+.2f}% · 차이 {r.mean()-rr.mean():+.2f}%p 하한 {d:+.2f}\n  ①~⑤ {T} → {'가상매매 후보' if all(T) else '탈락'}")
    X = R[R[:, 0] == 9]; print("\n## F 무작위 SHORT 24시간")
    for un, mk in (("전체", X[:, 1] > 0), ("3배↑", X[:, 1] >= 3)):
        for c, tf in ((5, "4시간"), (6, "1일")):
            w = []
            for pr in (X[:, 3] < sp, X[:, 3] >= sp):
                a, b = X[mk & pr & (X[:, c] == 1 * -1)], X[mk & pr & (X[:, c] == 1)]                 # −1 = SHORT 쪽 모양(내 편)
                w.append((a[:, 4].mean() * 100, len(a), b[:, 4].mean() * 100, len(b), boot(a[:, 4] * 100, a[:, 3], rng, b[:, 4] * 100, b[:, 3])) if min(len(a), len(b)) > 20 else (np.nan, len(a), np.nan, len(b), np.nan))
            ok = len(w) == 2 and w[0][0] > w[0][2] and w[1][0] > w[1][2] and w[1][4] > 0; print(f"  {un} {tf}: " + " → ".join(f"내 편 {a:+.2f}%({n}) 반대 {b:+.2f}%({m}) 차이 {a-b:+.2f} 하한 {lo:+.2f}" for a, n, b, m, lo in w), "→", "근거 됨" if ok else "근거 안 됨")


if __name__ == "__main__": main()
