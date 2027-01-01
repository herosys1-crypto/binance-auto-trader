"""SHORT 두 번 실패 → 셋째는 LONG (nth_entry_study 통과 칸) 깨 보기.

사전등록(돌리기 전 고정 · Claude가 정함). 대상 = 21~23 의 90% 하한이 가장 높았던 한 칸: 1시간봉 · 탐색 SHORT 손절15/익절20 · 둘째 손절 다음 봉 LONG 손절25/익절100/최대14일.
 ① 비용 왕복 0.6% 평균>0  ② 1시간 늦게 평균>0  ③ 이웃 8개(배수 2.5·4, 탐색 손절 12·18, LONG 손절 20·30, 익절 80·150) 두 기간 평균 모두>0, 24~26 90% 하한>0 이 6개↑
 ④ 해마다(21~26) 평균>0 이 5해↑  ⑤ 같은 시기·같은 조건(3배↑·거래대금)의 무작위 LONG(같은 청산)보다 높고 차이 90% 하한>0  ⑥ 계좌 1만(한 번에 1,000, 동시 10자리, 시간마다 평가) 두 기간 이익·낙폭 40% 이하
 여섯 모두면 가상매매 후보. Fix 607(첫 실패 뒤 LONG 손절25/익절100/7일)과의 비교도 적는다: 첫 실패 뒤 LONG 을 같은 청산으로 쟀을 때. 탐색 SHORT 두 번의 손익 합도 따로 적는다. 주문 없음."""
import os, sys, time
import numpy as np
from concurrent.futures import ProcessPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import third_entry_study_2027_01_01 as M
P, J, T0, fund, leave, roll = M.P, M.J, M.T0, M.fund, M.leave, M.roll; SP = 1704067200
V = [("기준", 3, .15, .25, 1., 0), ("2.5배", 2.5, .15, .25, 1., 0), ("4배", 4, .15, .25, 1., 0), ("탐색12", 3, .12, .25, 1., 0), ("탐색18", 3, .18, .25, 1., 0), ("손절20", 3, .15, .2, 1., 0), ("손절30", 3, .15, .3, 1., 0), ("익절80", 3, .15, .25, .8, 0), ("익절150", 3, .15, .25, 1.5, 0), ("1시간 늦게", 3, .15, .25, 1., 1)]


def job(j):
    x = np.asarray(np.load(P, mmap_mode="r")[:, j], "f8"); f = np.where(np.isfinite(x[:, 3]))[0]
    if len(f) < 480: return []
    a0 = int(f[0] + (-T0 % 4 - f[0]) % 4); x = x[a0:f[-1] + 1]; n = len(x) // 4 * 4; x = x[:n]
    if not np.isfinite(x[0, 3]): return []
    o, h, l, c, q = x.T; bad = ~np.isfinite(c); c = c[np.maximum.accumulate(np.where(bad, 0, np.arange(n)))]; o, h, l = (np.where(bad, c, z) for z in (o, h, l)); cq = np.r_[0, np.cumsum(np.nan_to_num(q))]; kf, rf = fund(J["syms"][j]); cf = np.r_[0, np.cumsum(rf)] if len(kf) else None; out = []
    def one(tag, k, s, e, sl, tp, hold, path=False):
        z = min(e + hold, n); px, m, why = leave(o[e:z], h[e:z], l[e:z], c[e:z], s, sl, tp); fd = 0.
        if cf is not None: A, B = np.searchsorted(kf, [T0 + a0 + e + 1, T0 + a0 + e + m + 1]); fd = s * (cf[B] - cf[A])
        pt = None
        if path: pt = s * (c[e:e + m + 1] / o[e] - 1) * 100; pt[-1] = (s * (px / o[e] - 1) - .002 - fd) * 100
        out.append((tag, k, j, (T0 + a0 + e) * 3600, (s * (px / o[e] - 1) - .002 - fd) * 100, m + 1, pt)); return m, why
    h7, l30, ext = roll(h, 168, np.max), roll(l, 720, np.min), roll(h, 3, np.max); i = np.arange(1, n - 1); base = (ext[i] >= h7[i]) & (c[i] < o[i]) & (c[i] < c[i - 1]) & (i >= 336); qv = cq[i + 1] - cq[np.maximum(i - 23, 0)] >= 1e7; base &= qv & ~bad[i] & ~bad[i + 1]
    for v, (_, mu, a, sl, tp, dl) in enumerate(V):
        k = 0; top = 0.; fr = 0; lt = -9999
        for e in (i[base & (h7[i] >= mu * l30[i])] + 1).tolist():
            if e < fr or e >= n - 1: continue
            if k and e - lt > 720: k = 0; top = 0.
            if k and ext[e - 1] <= top: continue
            m, why = one("s", v * 10 + min(k + 1, 9), -1, e, a, .2, 168); k += 1; top = ext[e - 1]; lt = e; fr = e + m + 1
            if why >= 0: k = 0; top = 0.; continue
            g = fr + dl
            if k <= 2 and g < n - 1 and not bad[g]: one("L", v * 10 + k, 1, g, sl, tp, 336, v == 0)
    fr = 0
    for e in (i[qv & ~bad[i + 1] & (i >= 336) & (h7[i] >= 3 * l30[i])] + 1).tolist():
        if e >= fr and (e * 2654435761 + j * 40503) % 997 < 40: fr = e + one("r", 0, 1, e, .25, 1., 336)[0] + 1
    return out


def boot(r, t, rng, r2=None, t2=None):
    w = np.r_[t, t2] // 604800 if r2 is not None else t // 604800; u, z = np.unique(w, return_inverse=True); k = len(r); ix = rng.integers(0, len(u), (3000, len(u))); f = lambda z, r: np.bincount(z, r, len(u))[ix].sum(1) / np.maximum(np.bincount(z, minlength=len(u))[ix].sum(1), 1); m = f(z[:k], r)
    return np.quantile(m - f(z[k:], r2) if r2 is not None else m, .1)


def main():
    with ProcessPoolExecutor(6) as ex: R = [y for x in ex.map(job, range(len(J["syms"])), chunksize=4) for y in x]
    rng = np.random.default_rng(4)
    if M.DEC:
        for y in R:
            if y[0] == "L" and y[1] in (1, 2) and y[3] >= 1796083200: print(J["syms"][y[2]], f"{y[1]}번 실패 뒤 LONG", time.strftime("%m-%d %H시", time.gmtime(y[3] + 32400)), f"{y[4]:+.1f}% ({y[5]}시간)")
        return
    R = [y for y in R if 1609459200 <= y[3] < 1796083200]; g = lambda tag, k, late=None: np.array([(y[4], y[3], y[2]) for y in R if y[0] == tag and y[1] == k and (late is None or (y[3] >= SP) == late)], "f8").reshape(-1, 3); nb = []
    for v, z in enumerate(V):
        a, b = g("L", v * 10 + 2, False), g("L", v * 10 + 2, True); lo = boot(b[:, 0], b[:, 1], rng); nb.append((a[:, 0].mean(), b[:, 0].mean(), lo)); print(f"  {z[0]:7s} {len(a)}건 {a[:,0].mean():+.1f}% | {len(b)}건 {b[:,0].mean():+.1f}% 하한 {lo:+.1f} 이김 {np.mean(b[:,0]>0)*100:.0f}% 가운데 {np.median(b[:,0]):+.1f}%")
    A = g("L", 2); yr = {y: (A[[time.gmtime(t).tm_year == y for t in A[:, 1]], 0]) for y in range(2021, 2027)}; print("  해마다", {y: (len(v), round(v.mean(), 1)) for y, v in yr.items() if len(v)})
    for lb, late in (("21~23", False), ("24~26", True)):
        a, r, f = g("L", 2, late), g("r", 0, late), g("L", 1, late); s1, s2 = g("s", 1, late)[:, 0], g("s", 2, late)[:, 0]; d = boot(a[:, 0], a[:, 1], rng, r[:, 0], r[:, 1]); d1 = boot(a[:, 0], a[:, 1], rng, f[:, 0], f[:, 1])
        print(f"  {lb} 둘째 뒤 {a[:,0].mean():+.1f} · 무작위 LONG {len(r)}건 {r[:,0].mean():+.1f}(차이 하한 {d:+.1f}) · 첫째 뒤 LONG {len(f)}건 {f[:,0].mean():+.1f}(차이 하한 {d1:+.1f}) · 탐색 SHORT 첫째 {len(s1)}건 {s1.mean():+.1f} 둘째 {len(s2)}건 {s2.mean():+.1f}")
    rr = d; acc = []
    for lb, late in (("21~23", False), ("24~26", True)):
        T = sorted((y for y in R if y[0] == "L" and y[1] == 2 and (y[3] >= SP) == late), key=lambda y: y[3]); t0 = T[0][3] // 3600; n = max(y[3] // 3600 + y[5] for y in T) - t0 + 1; D = np.zeros(n); busy = []; k = 0
        for y in T:
            e = y[3] // 3600 - t0; busy = [b for b in busy if b > e]
            if len(busy) >= 10: continue
            busy.append(e + y[5]); k += 1; D[e:e + y[5]] += np.diff(np.r_[0, y[6]]) * 10
        E = 10000 + np.cumsum(D); pk = np.maximum.accumulate(E); dd = ((pk - E) / pk).max(); acc.append((E[-1] > 10000, dd <= .4)); print(f"  계좌 {lb}: {k}건 · 1만 → {E[-1]:,.0f} (한 해 {(E[-1]-10000)/(n/8766):+,.0f}) · 낙폭 {dd*100:.0f}%")
    T = [A[A[:, 1] >= SP, 0].mean() - .4 > 0, nb[9][1] > 0, all(x[0] > 0 and x[1] > 0 for x in nb[1:9]) and sum(x[2] > 0 for x in nb[1:9]) >= 6, sum(v.mean() > 0 for v in yr.values() if len(v)) >= 5, rr > 0, all(x and y for x, y in acc)]; print("  ①~⑥", T, "→", "가상매매 후보" if all(T) else "탈락")


if __name__ == "__main__": main()
