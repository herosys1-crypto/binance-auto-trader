"""1배 LONG 사다리 1,000 → 2,000 → 3,000 → 4,000 (2027-01-02 사장님 「금액을 1000 → 2000 → 3000 → 4000으로 사다리 진입은 롱 1배속으로」).

사전등록(돌리기 전 고정 · 금액은 사장님, 나머지 숫자는 Claude가 정함). 주문 없음. 1배 = 금액이 곧 포지션 크기, 손절 없음, 비용 0.2%+펀딩.
 첫 진입 신호 4: 급등 초입(Fix 611) · 3번째 LONG · 4번째 LONG(Fix 610 자리) · 급락 반등(24시간 −25%, 30일 새 저가 뒤 양봉이 앞 종가 위로, 거래대금 1천만↑).
 더 사기: 첫 진입가에서 간격 g 마다 — 내릴 때 / 오를 때 × g(10·20·30%). 익절 = 평균 진입가에서 +10·20·50% 에 모두. 기간 = 첫 진입 뒤 30·60일째 모두 정리. → 4×2×3×3×2 = 144칸.
 같은 봉이면 더 사기를 먼저 하고 그 봉의 익절은 세지 않는다. 한 종목에 사다리 하나. 결과 = 순환 하나의 손익 USDT(준비금 10,000 기준).
 고르기 21~23: 30순환↑·평균>0·주 묶음 90% 하한>0. 확인 24~26: 평균>0·95% 하한>0·5주 빼도>0·5종목 빼도>0·같은 사다리의 무작위 진입보다 90% 하한으로 높음·가장 나쁜 순환을 세 번 더 겪어도 평균>0.
 통과(없으면 고른 것 가운데 확인 평균이 가장 나은 3칸)에는 10만 USDT 계좌(동시 10순환, 날마다 평가)의 수익·낙폭과, 같은 준비금을 처음에 한 번에 넣을 때 · 2,500씩 똑같이 나눌 때를 나란히 적는다."""
import os, sys, pickle, itertools
import numpy as np
from concurrent.futures import ProcessPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import surge_start_confirm_study_2027_01_02 as C
P, J, T0, SP, BT = C.P, C.J, C.T0, C.SP, C.BT; OUT = os.environ["OUTDIR"]; SIG = ["급등 초입", "3번째 LONG", "4번째 LONG", "급락 반등", "무작위"]; SZ = {"사다리": (1000, 2000, 3000, 4000), "한번에": (10000,), "똑같이": (2500,) * 4}
G = list(itertools.product((-1, 1), (.1, .2, .3), (.1, .2, .5), (720, 1440)))


def cycle(o, h, l, c, d, g, tp, size):
    """(평균 사기 전 채움 [(봉, 값, 금액)], 나간 봉, 나간 값)"""
    n = len(c); lv = [o[0]] + [o[0] * (1 + d * g * k) for k in range(1, len(size))]; x = np.minimum.accumulate(l) if d < 0 else np.maximum.accumulate(h); fill = [(0, o[0], size[0])]; i = 0; qty = size[0] / o[0]; amt = size[0]; k = 1
    while True:
        nx = n if k >= len(size) else int(np.searchsorted(-x, -lv[k]) if d < 0 else np.searchsorted(x, lv[k])); take = amt / qty * (1 + tp); w = h[i + 1:nx] >= take                # 더 사는 봉 앞까지 익절을 본다
        if w.any(): return fill, i + 1 + int(np.argmax(w)), take
        if nx >= n: return fill, n - 1, c[-1]
        while k < len(size) and (l[nx] <= lv[k] if d < 0 else h[nx] >= lv[k]): px = (min if d < 0 else max)(lv[k], o[nx]) if nx else lv[k]; fill.append((nx, px, size[k])); qty += size[k] / px; amt += size[k]; k += 1
        i = nx


def entries(j):
    A = np.load(P, mmap_mode="r"); x = np.asarray(A[:, j], "f8"); f = np.where(np.isfinite(x[:, 3]))[0]
    if len(f) < 768 or j == BT: return None
    b = np.nan_to_num(np.asarray(A[:, BT, 3], "f8")); a0 = f[0]; x = x[a0:f[-1] + 1]; n = len(x); o, h, l, c, q = x.T; bad = ~np.isfinite(c); c = c[np.maximum.accumulate(np.where(bad, 0, np.arange(n)))]; o, h, l = (np.where(bad, c, z) for z in (o, h, l)); cq = np.r_[0, np.cumsum(np.nan_to_num(q))]; cb = np.r_[0, np.cumsum(b)]
    i = np.arange(720, n - 3); g = i + a0; ok = (cq[i + 1] - cq[i - 23] >= 1e7) & ~bad[i] & ~bad[i + 1]; lo = C.roll(l, 720, np.min); hi = C.roll(h, 720, np.max); v = ((cq[i + 1] - cq[i - 3]) / 4) / np.maximum((cq[i - 3] - cq[i - 171]) / 168, 1); r = c[i] / c[i - 24] - 1
    s0 = ok & (c[i] < 3 * lo[i]) & (c[i] > np.r_[hi[0], hi[:-1]][i]) & (v >= 5) & (r >= .3) & (b[g] > (cb[g + 1] - cb[g - 479]) / 480) if g[0] >= 479 else np.zeros(len(i), bool)
    low3 = np.minimum(np.minimum(l[i], l[i - 1]), l[i - 2]); s3 = ok & (r <= -.25) & (low3 <= lo[i]) & (c[i] > o[i]) & (c[i] > c[i - 1]); s4 = ok & ((i * 2654435761 + j * 40503) % 997 < 5); T = pickle.load(open(OUT + "/win_trades.pkl", "rb"))[0]; s = J["syms"][j]; own = lambda m: [e for e in sorted(int(y[2] // 3600) - T0 - a0 for y in T if y[0] == m and y[1] == s) if 0 <= e < n - 1]
    return a0, n, (o, h, l, c), [(i[s0] + 1).tolist(), own("fc_l3"), own("fc_l4"), (i[s3] + 1).tolist(), (i[s4] + 1).tolist()]


def job(j, keep=None):
    """keep = [(신호, 칸, 크기 이름)] 면 그 칸의 채움까지."""
    z = entries(j)
    if z is None: return []
    a0, n, (o, h, l, c), E = z; kf, rf = C.fund(J["syms"][j]); cf = np.r_[0, np.cumsum(rf)] if len(kf) else None; out = []
    for s, m, nm in keep or [(s, m, "사다리") for s in range(5) for m in range(len(G))]:
        d, g, tp, H = G[m]; fr = 0
        for e in E[s]:
            if e < fr: continue
            w = slice(e, min(e + H, n)); F, u, px = cycle(o[w], h[w], l[w], c[w], d, g, tp, SZ[nm]); y = 0.
            for b, p, a in F:
                y += a * (px / p - 1 - .002)
                if cf is not None: q0, q1 = np.searchsorted(kf, [T0 + a0 + e + b + 1, T0 + a0 + e + u + 1]); y -= a * (cf[q1] - cf[q0])
            fr = e + u + 1; used = sum(a for _, _, a in F); y = max(y, -used); t = (T0 + a0 + e) * 3600; out.append((s, m, j, t, (T0 + a0 + fr) * 3600, y, len(F), used) if keep is None else (s, m, nm, j, t, (T0 + a0 + fr) * 3600, y, [(T0 + a0 + e + b, p, a) for b, p, a in F]))
    return out


def acct(X, lo, hi, pan):
    X = sorted(X, key=lambda r: r[4]); op, take = [], []
    for r in X:
        if not lo <= r[4] < hi: continue
        op = [q for q in op if q[5] > r[4]]
        if len(op) < 10: op.append(r); take.append(r)
    days = np.arange(lo // 86400 + 1, hi // 86400 + 1); eq = np.zeros(len(days)); cl = {}
    for r in take:
        c = cl.setdefault(r[3], np.asarray(pan[:, r[3], 3], "f8")); last = 0.
        for k in range(max(0, int(r[4] // 86400 + 1 - days[0])), len(days)):
            h = int(days[k]) * 24
            if h * 3600 >= r[5]: eq[k:] += r[6]; break
            px = c[min(h - 1 - T0, len(c) - 1)]; last = sum(a * (px / p - 1) for b, p, a in r[7] if b < h) if np.isfinite(px) else last; eq[k] += last
    e = 1e5 + eq; m = np.r_[1e5, e[29::30]]; yr = len(e) / 365; return f"{len(take)}순환 한 해 {eq[-1]/yr:+,.0f} 낙폭 {(1-(e/np.maximum.accumulate(np.r_[1e5,e])[1:]).min())*100:.0f}% 이긴달 {np.mean(np.diff(m)>0)*100:.0f}% 최악달 {np.diff(m).min():+,.0f}"


def nm(s, m): d, g, tp, H = G[m]; return f"{SIG[s]} {'내리면' if d < 0 else '오르면'} {g*100:.0f}%마다 익절{tp*100:.0f} {H//24}일"


def main():
    n = range(len(J["syms"]))
    with ProcessPoolExecutor(4) as ex: R = np.array([y for x in ex.map(job, n, chunksize=4) for y in x], "f8")
    R = R[(R[:, 3] >= 1609459200) & (R[:, 3] < 1796083200)]; rng = np.random.default_rng(7); rows = []; drop = lambda X, key: (lambda z, r: r[~np.isin(z, np.argsort(-np.bincount(z, r))[:5])].mean())(np.unique(key, return_inverse=True)[1], X[:, 5])
    for s in range(4):
        for m in range(len(G)):
            X = R[(R[:, 0] == s) & (R[:, 1] == m)]; a, b = X[X[:, 3] < SP], X[X[:, 3] >= SP]; z = R[(R[:, 0] == 4) & (R[:, 1] == m) & (R[:, 3] >= SP)]
            if len(a) < 30 or len(b) < 30: continue
            la = C.boot(a[:, 5], a[:, 3], rng); lb = C.boot(b[:, 5], b[:, 3], rng, p=.05); df = C.boot(b[:, 5], b[:, 3], rng, z[:, 5], z[:, 3]); w5, c5 = drop(b, b[:, 3] // 604800), drop(b, b[:, 2]); hurt = (b[:, 5].sum() + 3 * b[:, 5].min()) / (len(b) + 3); pk = a[:, 5].mean() > 0 and la > 0; ok = pk and min(b[:, 5].mean(), lb, w5, c5, df, hurt) > 0
            rows.append((ok, pk, b[:, 5].mean(), s, m, a[:, 5].mean() > 0 and b[:, 5].mean() > 0, f"{'★통과' if ok else '고름 ' if pk else '     '} {nm(s,m):34s} | {len(a)} {a[:,5].mean():+,.0f} 하한{la:+,.0f} | {len(b)} {b[:,5].mean():+,.0f} 95%{lb:+,.0f} 5주{w5:+,.0f} 5종목{c5:+,.0f} 무작위차{df:+,.0f} 이김{np.mean(b[:,5]>0)*100:.0f}% 최악{b[:,5].min():+,.0f} 4단계{np.mean(b[:,6]==4)*100:.0f}% 넣은돈{b[:,7].mean():,.0f}"))
    print("볼 수 있는 칸", len(rows), "두 기간 이익", sum(r[5] for r in rows), "고름", sum(r[1] for r in rows), "통과", sum(r[0] for r in rows)); rows.sort(key=lambda r: (-int(r[0]), -int(r[1]), -r[2])); print("\n".join(r[6] for r in rows[:30]))
    for d in (-1, 1):
        for s in range(4): v = [r[2] for r in rows if r[3] == s and G[r[4]][0] == d]; print(f"  {SIG[s]} {'내리면' if d < 0 else '오르면'} 더 사기 — 24~26 평균의 평균 {np.mean(v):+,.0f} · 이익 칸 {sum(x > 0 for x in v)}/{len(v)}" if v else "")
    T = [r for r in rows if r[0]][:6] or [r for r in rows if r[1]][:3]; K = [(r[3], r[4], q) for r in T for q in SZ]; pan = np.load(P, mmap_mode="r")
    if K:
        with ProcessPoolExecutor(4) as ex: L = [y for x in ex.map(job, n, [K] * len(n), chunksize=4) for y in x]
        for k in K:
            X = [r for r in L if r[:3] == k]; print(f"  {nm(*k[:2])} · {k[2]} → 21~23 " + acct(X, 1625097600, SP, pan) + " | 24~26 " + acct(X, SP, 1796083200, pan) + f" · 순환 평균 {np.mean([r[6] for r in X if r[4] >= SP]):+,.0f}")


if __name__ == "__main__": main()
