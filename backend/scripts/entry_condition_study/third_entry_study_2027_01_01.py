"""첫째·둘째는 실패한다고 보고 셋째가 진짜인 포지션 (2027-01-01 사장님 「첫진입이나 두번째 진입이 실패 한다 생각하고 3번째가 진짜인 포지션을 기획해줘」).

사전등록(돌리기 전 고정 · 배수 3은 사장님, 나머지 숫자는 Claude가 정함). 684종목 1시간봉 2021~2026-11, 24시간 거래대금 1천만↑, 상장 14일↑, 비용 0.2%+실제 펀딩비, 다음 봉 시가 진입.
 SHORT = 7일 새 고점이 30일 저가의 3배↑ 이고 최근 3봉 안에 나온 뒤 음봉으로 꺾임.  LONG = 반대(7일 새 저점, 30일 고가의 절반 이하, 양봉으로 튐).
 차례: 탐색 진입(손절 a, 익절 20%, 최대 7일)이 손절되면 1번 실패. 그 뒤 앞 고점을 넘는 새 고점(LONG 은 더 낮은 저점)에서 꺾이면 다음 차례. 손절이 아니면 차례는 처음으로. 30일 동안 새 신호가 없어도 처음으로.
 칸 = 방향2 × 봉(1h/4h)2 × 탐색 손절(8/15)2 × 셋째 손절(15/25)2 × 셋째 익절(20/40/60)3 = 48. 셋째 최대 14일. 같은 봉이면 손절 먼저, 진입 봉은 손절만, 갭이면 시가.
 고르기 2021~23: 셋째 40건↑·평균>0·주 묶음 90% 하한>0. 확인 2024~26: 평균·하한>0, 5주 빼도>0, 5종목 빼도>0, 같은 청산을 쓴 첫째보다 평균이 높음 → 모두면 가상매매 후보.
 돈 비교(고른 칸, 없으면 21~23 하한이 가장 높은 칸): ㉠ 100·300·1,200 모두 넣음  ㉡ 첫째·둘째는 세기만 하고 셋째에 1,200. 주문 없음."""
import os, json, sys
import numpy as np
from concurrent.futures import ProcessPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from numpy.lib.stride_tricks import sliding_window_view as sw
from big_win_short_funding_lib import fund
P = os.environ["PANEL"]; J = json.load(open(P + ".json")); T0 = J["t0"]; DEC = os.environ.get("MODE") == "dec"
MAIN = [(a, b) for a in (.15, .25) for b in (.2, .4, .6)]; SC = (.08, .15)
FLIP = [(a, b) for a in (.15, .25) for b in (.2, .4, 1.)]                 # nth_entry_study 가 쓰는 덧칸: 손절된 다음 봉에 반대로


def roll(x, n, f):
    y = np.r_[np.full(n - 1, x[0]), x]; return f(sw(y, n), axis=1)


def leave(o, h, l, c, s, sl, tp):
    p = o[0]; st, tk = p * (1 - s * sl), p * (1 + s * tp); H = l <= st if s > 0 else h >= st; K = h >= tk if s > 0 else l <= tk; K[0] = False
    i, k = (int(np.argmax(y)) if y.any() else 10**9 for y in (H, K))
    if i <= k and i < 10**9: return (min(st, o[i]) if s > 0 else max(st, o[i])) if i else st, i, -1
    return (tk, k, 1) if k < 10**9 else (c[-1], len(c) - 1, 0)


def job(j):
    x = np.asarray(np.load(P, mmap_mode="r")[:, j], "f8"); f = np.where(np.isfinite(x[:, 3]))[0]
    if len(f) < 24 * 20: return []
    off = -T0 % 4; a0 = int(f[0] + (off - f[0]) % 4); x = x[a0:f[-1] + 1]; n = len(x) // 4 * 4; x = x[:n]
    if not np.isfinite(x[0, 3]): return []
    o, h, l, c, q = x.T; bad = ~np.isfinite(c); c = c[np.maximum.accumulate(np.where(bad, 0, np.arange(n)))]; o, h, l = (np.where(bad, c, z) for z in (o, h, l)); cq = np.r_[0, np.cumsum(np.nan_to_num(q))]
    kf, rf = fund(J["syms"][j]); cf = np.r_[0, np.cumsum(rf)] if len(kf) else None
    def net(s, px, e, m):
        r = s * (px / o[e] - 1) - .002
        if cf is not None: A, B = np.searchsorted(kf, [T0 + a0 + e + 1, T0 + a0 + m + 1]); r -= s * (cf[B] - cf[A])
        return r * 100
    h7, l7, h30, l30 = roll(h, 168, np.max), roll(l, 168, np.min), roll(h, 720, np.max), roll(l, 720, np.min); out = []
    def flip(e, why):
        if why >= 0 or e >= n - 1 or bad[e]: return [np.nan] * len(FLIP)
        z = min(e + 336, n); return [net(-s, *(lambda q: (q[0], e, e + q[1]))(leave(o[e:z], h[e:z], l[e:z], c[e:z], -s, a, b))) for a, b in FLIP]
    for s in (-1, 1):
        for tf in (1, 4):
            O, C = o[::tf], c[tf - 1::tf]; e = np.arange(1, len(C)) * tf + tf; i = e - 1; w = 3 * tf                      # e = 다음 봉 시작
            ext = roll(h, w, np.max)[i] if s < 0 else roll(l, w, np.min)[i]
            g = (ext >= h7[i]) & (h7[i] >= 3 * l30[i]) if s < 0 else (ext <= l7[i]) & (h30[i] >= 2 * l7[i])
            g &= (s * (C[1:] - O[1:]) > 0) & (s * np.diff(C) > 0) & (i >= 336) & (e < n - 1); ee = e[g]; ee = ee[(cq[ee] - cq[ee - 24] >= 1e7) & ~bad[ee - 1] & ~bad[ee]]; xt = dict(zip(e[g].tolist(), ext[g].tolist()))
            for si, a in enumerate(SC):
                k = 0; top = None; fr = 0; lt = -10**9
                for e1 in ee.tolist():
                    if e1 < fr: continue
                    if k and e1 - lt > 720: k = 0; top = None
                    if k and not s * (xt[e1] - top) < 0: continue
                    z = min(e1 + 168, n); px, m, why = leave(o[e1:z], h[e1:z], l[e1:z], c[e1:z], s, a, .2); k += 1; top = xt[e1]; lt = e1; z = min(e1 + 336, n)
                    mr = []
                    for sl, tp in MAIN: p2, m2, _ = leave(o[e1:z], h[e1:z], l[e1:z], c[e1:z], s, sl, tp); mr.append(net(s, p2, e1, e1 + m2))
                    out.append([s, tf, si, k, j, (T0 + a0 + e1) * 3600, net(s, px, e1, e1 + m), why, o[e1]] + mr + flip(e1 + m + 1, why)); fr = e1 + m + 1
                    if why >= 0: k = 0; top = None
    return out


def boot(r, t, rng):
    u, z = np.unique(t // 604800, return_inverse=True); A, N = np.bincount(z, r), np.bincount(z); ix = rng.integers(0, len(u), (3000, len(u))); return np.quantile(A[ix].sum(1) / N[ix].sum(1), .1), A, z


def stat(X, col, rng):
    r = X[:, col]; lo, A, z = boot(r, X[:, 5], rng); y = np.unique(X[:, 4], return_inverse=True)[1]; B = np.bincount(y, r); d = lambda z, A: r[~np.isin(z, np.argsort(-A)[:5])].mean() if len(A) > 5 else -9.
    return len(r), r.mean(), lo, d(z, A), d(y, B), np.mean(r > 0) * 100


def main():
    with ProcessPoolExecutor(6) as ex: R = np.array([y for x in ex.map(job, range(len(J["syms"])), chunksize=4) for y in x], "f8")
    if DEC:
        import time
        for nm in ("MAGMAUSDT",):
            if nm in J["syms"]:
                for y in R[(R[:, 4] == J["syms"].index(nm)) & (R[:, 0] == -1)]: print(nm, f"{int(y[1])}h 탐색손절{SC[int(y[2])]*100:.0f} {int(y[3])}번째", time.strftime("%m-%d %H시", time.gmtime(y[5] + 32400)), f"진입 {y[8]:.4f} 탐색 {y[6]:+.1f}% 셋째식 " + " ".join(f"{v:+.0f}" for v in y[9:15]))
        R = R[R[:, 5] >= 1796083200]
        for s in (-1, 1):
            X = R[(R[:, 0] == s) & (R[:, 3] == 3)]; print("12월 셋째", "SHORT" if s < 0 else "LONG", len(X), X[:, 9:15].mean(0).round(1) if len(X) else "")
        return
    R = R[(R[:, 5] >= 1609459200) & (R[:, 5] < 1796083200)]; sp = 1704067200; rng = np.random.default_rng(5); best = []; npick = nok = 0
    for s in (-1, 1):
        for tf in (1, 4):
            for si in (0, 1):
                X = R[(R[:, 0] == s) & (R[:, 1] == tf) & (R[:, 2] == si)]; a, b = X[X[:, 5] < sp], X[X[:, 5] >= sp]; print(f"\n== {'SHORT' if s<0 else 'LONG'} {tf}h 탐색손절 {SC[si]*100:.0f}%")
                for k in range(1, 7): print(f"  {k}번째: " + " | ".join(f"{lb} {m.sum()}건 탐색 {Y[m,6].mean():+.1f}% 손절됨 {np.mean(Y[m,7]<0)*100:.0f}% · 손절25익절40 {Y[m,13].mean():+.1f}%" if m.sum() > 9 else f"{lb} {m.sum()}건" for lb, Y, m in (("21~23", a, a[:, 3] == k), ("24~26", b, b[:, 3] == k))))
                for mi, (sl, tp) in enumerate(MAIN):
                    u, v = a[a[:, 3] == 3], b[b[:, 3] == 3]
                    if len(u) < 15 or len(v) < 15: print("  표본 부족"); break
                    p, w = stat(u, 9 + mi, rng), stat(v, 9 + mi, rng); f1 = b[b[:, 3] == 1, 9 + mi].mean(); pick = p[0] >= 40 and p[1] > 0 and p[2] > 0; ok = pick and min(w[1:5]) > 0 and w[1] > f1; npick += pick; nok += ok; best.append((pick, p[2] if p[0] >= 40 else -99, s, tf, si, mi, ok))
                    fm = lambda q: f"{q[0]:4d}건 {q[1]:+5.1f} 하한{q[2]:+5.1f} 5주{q[3]:+5.1f} 5종목{q[4]:+5.1f} 이김{q[5]:.0f}%"; print(f"  {'★통과' if ok else '고름' if pick else '   '} 셋째 손절{sl*100:.0f} 익절{tp*100:.0f} | {fm(p)} | {fm(w)} | 첫째 {f1:+.1f}")
    print(f"\n고름 {npick} 통과 {nok} / 48")
    for s0 in (-1, 1):
        _, _, s, tf, si, mi, ok = max(z for z in best if z[2] == s0); X = R[(R[:, 0] == s) & (R[:, 1] == tf) & (R[:, 2] == si)]; X = X[np.lexsort((X[:, 5], X[:, 4]))]
        print(f"\n## 돈 비교 {'SHORT' if s<0 else 'LONG'} {tf}h 탐색{SC[si]*100:.0f} 셋째{MAIN[mi]}")
        for lb, m in (("21~23", X[:, 5] < sp), ("24~26", X[:, 5] >= sp)):
            Y = X[m]; yr = (Y[-1, 5] - Y[:, 5].min()) / 31557600; yr = (Y[:, 5].max() - Y[:, 5].min()) / 31557600
            A = np.where(Y[:, 3] == 1, Y[:, 6], np.where(Y[:, 3] == 2, 3 * Y[:, 6], np.where(Y[:, 3] == 3, 12 * Y[:, 9 + mi], 0))); B = np.where(Y[:, 3] == 3, 12 * Y[:, 9 + mi], 0); ix = np.argsort(Y[:, 5])
            for nm, V in (("㉠ 모두 넣음", A), ("㉡ 셋째만", B)): e = np.cumsum(V[ix]); print(f"  {lb} {nm}: 한 해 {e[-1]/yr:+,.0f} USDT · 가장 큰 낙폭 {np.max(np.maximum.accumulate(np.r_[0,e])[1:]-e):,.0f} · 첫째 {np.sum(Y[:,3]==1)} 둘째 {np.sum(Y[:,3]==2)} 셋째 {np.sum(Y[:,3]==3)}번")


if __name__ == "__main__": main()
