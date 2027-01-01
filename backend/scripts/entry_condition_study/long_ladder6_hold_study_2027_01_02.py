"""1배 LONG 6단계 사다리 끝까지 버티기 (2027-01-02 사장님 「손절은 없어 5번째 10000 6번째 20000 끝까지 롱으로 버티는거야」).

사전등록(돌리기 전 고정 · 금액은 사장님, 나머지는 Claude가 정함). 주문 없음. 1,000→2,000→3,000→4,000→10,000→20,000 = 40,000 USDT, 1배, 손절 없음, 비용 0.2%+펀딩.
 신호 4(급등 초입 · 3번째 · 4번째 · 급락 반등)는 long_ladder_1x_study 와 같다. 더 사기 = 바로 앞 단계 값에서 g(10·20·30%) 내릴 때마다 / 오를 때마다. 익절 = 평균가 +10·20·50%. 기간 = 끝까지(익절할 때까지) · 비교용 30일. → 144칸.
 끝까지 못 나온 순환은 마지막 값(상장폐지 마지막 값 · 자료 끝)으로 손익을 센다 — 물린 것을 빼지 않는다. 21~23 은 2023 말까지만 보고 그때 값으로 평가한다(뒤를 미리 보지 않게).
 고르기·확인 기준은 long_ladder_1x_study 와 같다(무작위 진입도 같은 사다리). 통과(없으면 「끝까지」 가운데 고른 것 중 확인 평균이 나은 3칸)는 40만 USDT 계좌(동시 10순환, 날마다 평가)의 수익·낙폭과 물린 순환 수를 적는다."""
import os, sys, itertools
import numpy as np
from concurrent.futures import ProcessPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import long_ladder_1x_study_2027_01_02 as Z
C, J, T0, SP, SIG = Z.C, Z.J, Z.T0, Z.SP, Z.SIG; SZ = (1000, 2000, 3000, 4000, 10000, 20000); BIG = 10 ** 6; CUT = SP // 3600 - T0
G = list(itertools.product((-1, 1), (.1, .2, .3), (.1, .2, .5), (BIG, 720)))


def cycle(o, h, l, c, mn, mx, d, g, tp):
    n = len(c); x = mn if d < 0 else mx; fill = [(0, o[0], SZ[0])]; i = 0; qty = SZ[0] / o[0]; amt = SZ[0]; k = 1; lv = [o[0] * (1 + d * g) ** m for m in range(len(SZ))]
    while True:
        nx = n if k >= len(SZ) else int(np.searchsorted(-x, -lv[k]) if d < 0 else np.searchsorted(x, lv[k])); take = amt / qty * (1 + tp); w = h[i + 1:nx] >= take
        if w.size and (m := int(np.argmax(w))) >= 0 and w[m]: return fill, i + 1 + m, take, True
        if nx >= n: return fill, n - 1, c[-1], False
        while k < len(SZ) and (l[nx] <= lv[k] if d < 0 else h[nx] >= lv[k]): px = (min if d < 0 else max)(lv[k], o[nx]) if nx else lv[k]; fill.append((nx, px, SZ[k])); qty += SZ[k] / px; amt += SZ[k]; k += 1
        i = nx


def job(j, keep=None):
    z = Z.entries(j)
    if z is None: return []
    a0, n, (o, h, l, c), E = z; kf, rf = C.fund(J["syms"][j]); cf = np.r_[0, np.cumsum(rf)] if len(kf) else None; out = []; cut = CUT - a0; cm = {}
    def cum(e, N):
        if (e, N) not in cm: cm[e, N] = np.minimum.accumulate(l[e:N]), np.maximum.accumulate(h[e:N])
        return cm[e, N]
    for s, m in keep or [(s, m) for s in range(5) for m in range(len(G))]:
        d, g, tp, H = G[m]
        for part, N, ok in ((0, min(n, max(cut, 0)), lambda e: e < cut - 1), (1, n, lambda e: e >= cut)):
            fr = 0
            for e in E[s]:
                if e < fr or not ok(e): continue
                end = min(e + H, N); mn, mx = cum(e, N); q = end - e; F, u, px, won = cycle(o[e:end], h[e:end], l[e:end], c[e:end], mn[:q], mx[:q], d, g, tp); y = 0.
                for b, p, a in F:
                    y += a * (px / p - 1 - .002)
                    if cf is not None: q0, q1 = np.searchsorted(kf, [T0 + a0 + e + b + 1, T0 + a0 + e + u + 1]); y -= a * (cf[q1] - cf[q0])
                fr = e + u + 1; used = sum(a for _, _, a in F); y = max(y, -used); t = (T0 + a0 + e) * 3600
                out.append((s, m, j, t, (T0 + a0 + fr) * 3600, y, len(F), used, won, u / 24) if keep is None else (s, m, "", j, t, (T0 + a0 + fr) * 3600, y, [(T0 + a0 + e + b, p, a) for b, p, a in F], won))
    return out


def nm(s, m): d, g, tp, H = G[m]; return f"{SIG[s]} {'내리면' if d < 0 else '오르면'} {g*100:.0f}% 익절{tp*100:.0f} {'끝까지' if H == BIG else '30일'}"


def acct(X, lo, hi, pan, cap=4e5):
    op, take = [], []
    for r in sorted(X, key=lambda r: r[4]):
        if not lo <= r[4] < hi: continue
        op = [q for q in op if q[5] > r[4]]
        if len(op) < 10: op.append(r); take.append(r)
    days = np.arange(lo // 86400 + 1, hi // 86400 + 1); eq = np.zeros(len(days))
    for r in take:
        c = np.asarray(pan[:, r[3], 3], "f8"); last = 0.
        for k in range(max(0, int(r[4] // 86400 + 1 - days[0])), len(days)):
            h = int(days[k]) * 24
            if h * 3600 >= r[5]: eq[k:] += r[6]; break
            v = c[min(h - 1 - T0, len(c) - 1)]; last = sum(a * (v / p - 1) for b, p, a in r[7] if b < h) if np.isfinite(v) else last; eq[k] += last
    e = cap + eq; m = np.r_[cap, e[29::30]]; return f"{len(take)}순환 한 해 {eq[-1]/len(e)*365:+,.0f}({eq[-1]/len(e)*365/cap*100:+.0f}%) 낙폭 {(1-(e/np.maximum.accumulate(np.r_[cap,e])[1:]).min())*100:.0f}% 이긴달 {np.mean(np.diff(m)>0)*100:.0f}% 최악달 {np.diff(m).min():+,.0f}"


def main():
    n = range(len(J["syms"]))
    with ProcessPoolExecutor(4) as ex: R = np.array([y for x in ex.map(job, n, chunksize=4) for y in x], "f8")
    R = R[(R[:, 3] >= 1609459200) & (R[:, 3] < 1796083200)]; rng = np.random.default_rng(9); rows = []; drop = lambda X, key: (lambda z, r: r[~np.isin(z, np.argsort(-np.bincount(z, r))[:5])].mean())(np.unique(key, return_inverse=True)[1], X[:, 5])
    for s in range(4):
        for m in range(len(G)):
            X = R[(R[:, 0] == s) & (R[:, 1] == m)]; a, b = X[X[:, 3] < SP], X[X[:, 3] >= SP]; z = R[(R[:, 0] == 4) & (R[:, 1] == m) & (R[:, 3] >= SP)]
            if len(a) < 30 or len(b) < 30: continue
            la = C.boot(a[:, 5], a[:, 3], rng); lb = C.boot(b[:, 5], b[:, 3], rng, p=.05); df = C.boot(b[:, 5], b[:, 3], rng, z[:, 5], z[:, 3]); w5, c5 = drop(b, b[:, 3] // 604800), drop(b, b[:, 2]); hurt = (b[:, 5].sum() + 3 * b[:, 5].min()) / (len(b) + 3); pk = a[:, 5].mean() > 0 and la > 0; ok = pk and min(b[:, 5].mean(), lb, w5, c5, df, hurt) > 0
            rows.append((ok, pk, b[:, 5].mean(), s, m, a[:, 5].mean() > 0 and b[:, 5].mean() > 0, f"{'★통과' if ok else '고름 ' if pk else '     '} {nm(s,m):30s} | {len(a)} {a[:,5].mean():+,.0f} 하한{la:+,.0f} | {len(b)} {b[:,5].mean():+,.0f} 95%{lb:+,.0f} 5주{w5:+,.0f} 5종목{c5:+,.0f} 무작위차{df:+,.0f} 이김{np.mean(b[:,5]>0)*100:.0f}% 최악{b[:,5].min():+,.0f} 6단계{np.mean(b[:,6]==6)*100:.0f}% 익절못함{np.mean(b[:,8]==0)*100:.0f}% 보유 가운데{np.median(b[:,9]):.0f}일·긴10%{np.quantile(b[:,9],.9):.0f}일"))
    print("볼 수 있는 칸", len(rows), "두 기간 이익", sum(r[5] for r in rows), "고름", sum(r[1] for r in rows), "통과", sum(r[0] for r in rows)); rows.sort(key=lambda r: (-int(r[0]), -int(r[1]), -r[2])); print("\n".join(r[6] for r in rows[:22]))
    for H in (BIG, 720):
        for d in (-1, 1): print("  ", "끝까지" if H == BIG else "30일", "내리면" if d < 0 else "오르면", " · ".join(f"{SIG[s]} {np.mean(v):+,.0f}({sum(x>0 for x in v)}/{len(v)})" for s in range(4) if (v := [r[2] for r in rows if r[3] == s and G[r[4]][0] == d and G[r[4]][3] == H])))
    K = [(r[3], r[4]) for r in rows if r[0] and G[r[4]][3] == BIG][:3] or [(r[3], r[4]) for r in rows if r[1] and G[r[4]][3] == BIG][:3]; K += [(s, m + 1) for s, m in K]; pan = np.load(Z.P, mmap_mode="r")
    if K:
        with ProcessPoolExecutor(4) as ex: L = [y for x in ex.map(job, n, [K] * len(n), chunksize=4) for y in x]
        for k in K: X = [r for r in L if r[:2] == k]; b = [r for r in X if r[4] >= SP]; lose = [r for r in b if not r[8] and r[6] < 0]; print(f"  {nm(*k)} → 21~23 " + acct(X, 1625097600, SP, pan) + " | 24~26 " + acct(b, SP, 1796083200, pan) + f" · 못 나온 손실 {len(lose)}/{len(b)} 합 {sum(r[6] for r in lose):+,.0f} · 이익 합 {sum(r[6] for r in b if r[6]>0):+,.0f}")


if __name__ == "__main__": main()
