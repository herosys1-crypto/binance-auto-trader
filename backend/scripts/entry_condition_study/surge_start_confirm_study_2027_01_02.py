"""급등 초입 LONG 두 번째 — 쫓아가지 않고 확인한 뒤 (2027-01-02).

첫 시험(surge_start_long_study, 막 터질 때 바로 사기 192칸)이 두 기간 다 이익 0칸으로 끝난 것을 본 뒤의 두 번째 시도다. 사전등록(돌리기 전 고정 · Claude가 정함).
 공통: 1시간봉 · 30일 저가의 3배 미만(일반 급등 전) · 24시간 거래대금 1천만↑ · 터짐 = 앞 N일(7·30) 최고가를 종가로 넘고 4시간 거래대금 5배↑ · 24시간 +20%↑.
 가) 아주 센 터짐만: 24시간 +30 · +50%↑ 면 바로.  나) 눌림: 터진 뒤 72시간 안에 최고가에서 10 · 20% 눌리고, 넘었던 가격은 지킨 채 양봉으로 앞 봉 고가를 넘으면.
 다) 버팀: 터진 뒤 24 · 48시간 동안 종가가 넘었던 가격 아래로 안 내려가고 그 뒤(72시간 안) 새 최고가로 마감하면.
 칸 = 방식 3 × 값 2 × N 2 × 비트코인(20일 평균 위 / 상관없음) 2 × 나가기 6 = 144. 고르기·확인 기준은 첫 시험과 같다. 주문 없음."""
import os, sys, itertools, time
import numpy as np
from concurrent.futures import ProcessPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import third_entry_study_2027_01_01 as M
P, J, T0, fund, leave, roll = M.P, M.J, M.T0, M.fund, M.leave, M.roll; SP = 1704067200; BT = J["syms"].index("BTCUSDT")
SG = list(itertools.product("가나다", (0, 1), (168, 720), (0, 1))); EX = [(a, t) for a in (.10, .15) for t in (.5, 1., 0)]; HOLD = 336


def trail(o, h, l, c, a):
    st = np.maximum(o[0] * (1 - a), .8 * np.r_[o[0], np.maximum.accumulate(h)[:-1]]); st[0] = o[0] * (1 - a); H = l <= st
    if not H.any(): return c[-1], len(c) - 1
    i = int(np.argmax(H)); return (min(st[i], o[i]) if i else st[0]), i


def job(j, late=0, cost=.002, bound=3.):
    A = np.load(P, mmap_mode="r"); x = np.asarray(A[:, j], "f8"); f = np.where(np.isfinite(x[:, 3]))[0]
    if len(f) < 24 * 32 or j == BT: return []
    b = np.asarray(A[:, BT, 3], "f8"); a0 = f[0]; x = x[a0:f[-1] + 1]; n = len(x); o, h, l, c, q = x.T; bad = ~np.isfinite(c); c = c[np.maximum.accumulate(np.where(bad, 0, np.arange(n)))]; o, h, l = (np.where(bad, c, z) for z in (o, h, l)); cq = np.r_[0, np.cumsum(np.nan_to_num(q))]
    b = b[a0:a0 + n]; okb = np.isfinite(b); b = np.where(okb, b, 0.); cb = np.r_[0, np.cumsum(b)]; i = np.arange(720, n - 2 - late); bull = b[i] > (cb[i + 1] - cb[i - 479]) / 480
    kf, rf = fund(J["syms"][j]); cf = np.r_[0, np.cumsum(rf)] if len(kf) else None; sh = lambda z: np.r_[z[0], z[:-1]]
    l30 = roll(l, 720, np.min)[i]; h7, l7 = sh(roll(h, 168, np.max)), sh(roll(l, 168, np.min)); hh = {168: h7[i], 720: sh(roll(h, 720, np.max))[i]}; base = (c[i] < bound * l30) & (cq[i + 1] - cq[i - 23] >= 1e7) & ~bad[i] & ~bad[i + 1]
    v = ((cq[i + 1] - cq[i - 3]) / 4) / np.maximum((cq[i - 3] - cq[i - 171]) / 168, 1); r = c[i] / c[i - 24] - 1; quiet = (h7 / l7 - 1)[i - 24] <= .3; memo = {}; out = []
    def res(e, k):
        if (e, k) not in memo:
            z = min(e + HOLD, n); a, t = EX[k]; px, m = trail(o[e:z], h[e:z], l[e:z], c[e:z], a) if not t else leave(o[e:z], h[e:z], l[e:z], c[e:z], 1, a, t)[:2]; y = px / o[e] - 1 - cost
            if cf is not None: u, w = np.searchsorted(kf, [T0 + a0 + e + 1, T0 + a0 + e + m + 1]); y -= cf[w] - cf[u]
            memo[e, k] = (y * 100, m)
        return memo[e, k]
    three = lambda e: float(h[e:min(e + 720, n)].max() >= 3 * l[max(0, e - 720):e].min())
    ev = {}
    for N in (168, 720):
        g = base & (c[i] > hh[N]) & (v >= 5) & (r >= .2); lv = dict(zip((i[g]).tolist(), hh[N][g].tolist())); ev["가", 0, N] = i[g & (r >= .3)].tolist(); ev["가", 1, N] = i[g & (r >= .5)].tolist()
        for z, (pull, hold) in enumerate(((.1, 24), (.2, 48))):
            pu, ho, end = set(), set(), {"p": -1, "h": -1}
            for t, L in lv.items():
                if t > end["p"]:                                            # 앞 터짐을 보고 있는 동안은 새로 시작하지 않는다
                    pk = h[t]; dn = False; end["p"] = t + 72
                    for u in range(t + 1, min(t + 73, n - 2 - late)):
                        if c[u] < L: break
                        pk = max(pk, h[u]); dn = dn or l[u] <= pk * (1 - pull)
                        if dn and c[u] > o[u] and c[u] > h[u - 1]: pu.add(u); break
                if t > end["h"]:
                    end["h"] = t + hold + 72; w = c[t + 1:t + 1 + hold]
                    if len(w) == hold and w.min() >= L:
                        pk = h[t:t + 1 + hold].max()
                        for u in range(t + 1 + hold, min(t + 1 + hold + 72, n - 2 - late)):
                            if c[u] < L: break
                            if c[u] > pk: ho.add(u); break
                            pk = max(pk, h[u])
            ok = set(i[base].tolist()); ev["나", z, N] = sorted(pu & ok); ev["다", z, N] = sorted(ho & ok)
    BL = dict(zip(i.tolist(), bull.tolist()))
    for s, (W, V, N, B) in enumerate(SG):
        E = [u + 1 + late for u in ev[W, V, N] if not B or BL[u]]
        for k in range(6):
            fr = 0
            for e in E:
                if e < fr: continue
                y, m = res(e, k); fr = e + m + 1; out.append((s, k, j, (T0 + a0 + e) * 3600, y, three(e) if k == 0 else 0., c[e - 1 - late] / l[max(0, e - 720):e].min()))
    fr = 0
    for e in (i[base] + 1 + late).tolist():
        if e >= fr and (e * 2654435761 + j * 40503) % 997 < 4:
            fr = e + HOLD
            for k in range(6): out.append((99, k, j, (T0 + a0 + e) * 3600, res(e, k)[0], three(e), 0.))
    return out


def boot(r, t, rng, r2=None, t2=None, p=.1):
    w = np.r_[t, t2] // 604800 if r2 is not None else t // 604800; u, z = np.unique(w, return_inverse=True); k = len(r); ix = rng.integers(0, len(u), (2000, len(u))); f = lambda z, r: np.bincount(z, r, len(u))[ix].sum(1) / np.maximum(np.bincount(z, minlength=len(u))[ix].sum(1), 1); m = f(z[:k], r)
    return np.quantile(m - f(z[k:], r2) if r2 is not None else m, p)


def name(s, k): W, V, N, B = SG[s]; a, t = EX[k]; return f"{dict(가=('센터짐30','센터짐50'), 나=('눌림10','눌림20'), 다=('버팀24h','버팀48h'))[W][V]} {N//24}일고점 {'BTC↑' if B else '-'} 손절{a*100:.0f} {'익절%.0f' % (t*100) if t else '추적20'}"


def main():
    with ProcessPoolExecutor(6) as ex: R = np.array([y for x in ex.map(job, range(len(J["syms"])), chunksize=4) for y in x], "f8")
    np.save(os.environ["OUTDIR"] + "/surge_start2.npy", R); R = R[(R[:, 3] >= 1609459200) & (R[:, 3] < 1796083200)]; rng = np.random.default_rng(6); pick = ok = both = tot = 0; rows = []
    C = {(k, p): R[(R[:, 0] == 99) & (R[:, 1] == k) & ((R[:, 3] >= SP) == p)] for k in range(6) for p in (False, True)}
    for k in range(6): print("무작위", EX[k], " | ".join(f"{len(C[k,p])}건 {C[k,p][:,4].mean():+.2f}%" for p in (False, True)))
    drop = lambda X, key: (lambda z, r: r[~np.isin(z, np.argsort(-np.bincount(z, r))[:5])].mean())(np.unique(key, return_inverse=True)[1], X[:, 4])
    for s in range(len(SG)):
        for k in range(6):
            X = R[(R[:, 0] == s) & (R[:, 1] == k)]; a, b = X[X[:, 3] < SP], X[X[:, 3] >= SP]
            if len(a) < 60 or len(b) < 60: continue
            tot += 1; both += a[:, 4].mean() > 0 and b[:, 4].mean() > 0; la = boot(a[:, 4], a[:, 3], rng); lb = boot(b[:, 4], b[:, 3], rng, p=.05); pk = a[:, 4].mean() > 0 and la > 0; d = boot(b[:, 4], b[:, 3], rng, C[k, True][:, 4], C[k, True][:, 3]); w5, c5 = drop(b, b[:, 3] // 604800), drop(b, b[:, 2]); g = pk and min(b[:, 4].mean(), lb, w5, c5, d) > 0; pick += pk; ok += g
            rows.append((g, pk, la, f"{'★통과' if g else '고름 ' if pk else '     '} {name(s,k):48s} | {len(a)}건 {a[:,4].mean():+.1f} 하한{la:+.1f} | {len(b)}건 {b[:,4].mean():+.1f} 95%{lb:+.1f} 5주{w5:+.1f} 5종목{c5:+.1f} 무작위차{d:+.1f} 이김{np.mean(b[:,4]>0)*100:.0f}% 가운데{np.median(b[:,4]):+.0f}"))
    print(f"\n볼 수 있는 칸 {tot} · 두 기간 다 이익 {both} · 고름 {pick} · 통과 {ok}"); print("\n".join(r[3] for r in sorted(rows, key=lambda r: (-int(r[0]), -int(r[1]), -r[2]))[:26]))
    print("\n신호 뒤 30일 안에 3배까지 간 비율(24~26)·들어간 배수: "); 
    for s in (0, 4, 8, 12, 16, 20): X = R[(R[:, 0] == s) & (R[:, 1] == 0) & (R[:, 3] >= SP)]; print("  ", name(s, 0)[:36], len(X), f"{X[:,5].mean()*100:.0f}% · 저점의 {np.median(X[:,6]):.2f}배" if len(X) else "")
    print("   무작위", f"{C[0, True][:,5].mean()*100:.1f}%")


if __name__ == "__main__": main()
