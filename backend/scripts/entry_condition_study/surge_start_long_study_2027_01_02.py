"""급등 초입 LONG (2027-01-02 사장님 「급등 초입에 롱으로 진입하는 로직을 만들어줘」).

사전등록(돌리기 전 고정 · 숫자는 Claude가 정함). 684종목 1시간봉 2021~2026-11, 24시간 거래대금 1천만↑, 상장 30일↑, 다음 봉 시가 진입, 비용 0.2%+실제 펀딩비, 주문 없음.
 초입 = 종가가 아직 30일 저가의 2배 미만(사장님 기준 「일반 급등」은 3배). 막 터짐 = 1시간봉 종가가 앞 N일 최고가를 처음 넘고, 최근 4시간 거래대금이 앞 7일 시간 평균의 V배↑, 24시간 상승 R%↑.
 칸 = N(7·30일) × V(5·10배) × R(10·20%) × 앞 7일이 조용했나(변동폭 30% 이하 / 상관없음) × 비트코인(20일 평균 위 / 상관없음) × 손절(10·15%) × 나가기(익절 50·100%, 고점에서 20% 추적) = 192. 최대 14일, 같은 봉이면 손절 먼저, 같은 종목 겹침 없음.
 고르기 21~23: 60건↑·평균>0·주 묶음 90% 하한>0. 확인 24~26: 평균>0 · 95% 하한>0 · 5주 빼도>0 · 5종목 빼도>0 · 같은 조건(2배 미만·거래대금)의 무작위 LONG(같은 청산)보다 90% 하한으로 높음 → 모두면 「통과」, 그다음 깨 보기.
 참고로 「실제로 3배까지 간 급등 가운데 몇 %를 미리 잡았나 · 신호 가운데 몇 %가 3배까지 갔나」를 적는다."""
import os, sys, itertools, time
import numpy as np
from concurrent.futures import ProcessPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import third_entry_study_2027_01_01 as M
P, J, T0, fund, leave, roll = M.P, M.J, M.T0, M.fund, M.leave, M.roll; SP = 1704067200; BT = J["syms"].index("BTCUSDT")
SG = list(itertools.product((168, 720), (5, 10), (.1, .2), (0, 1), (0, 1))); EX = [(a, t) for a in (.10, .15) for t in (.5, 1., 0)]; HOLD = 336


def trail(o, h, l, c, a):
    st = np.maximum(o[0] * (1 - a), .8 * np.r_[o[0], np.maximum.accumulate(h)[:-1]]); st[0] = o[0] * (1 - a); H = l <= st
    if not H.any(): return c[-1], len(c) - 1
    i = int(np.argmax(H)); return (min(st[i], o[i]) if i else st[0]), i


def job(j, late=0, cost=.002, bound=2.):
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
    for s, (N, V, R, Q, B) in enumerate(SG):
        g = base & (c[i] > hh[N]) & (v >= V) & (r >= R)
        if Q: g &= quiet
        if B: g &= bull
        E = (i[g] + 1 + late).tolist()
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


def name(s, k): N, V, R, Q, B = SG[s]; a, t = EX[k]; return f"{N//24}일고점 거래{V}배 24h+{R*100:.0f}% {'조용' if Q else '-'} {'BTC↑' if B else '-'} 손절{a*100:.0f} {'익절%.0f' % (t*100) if t else '추적20'}"


def main():
    with ProcessPoolExecutor(6) as ex: R = np.array([y for x in ex.map(job, range(len(J["syms"])), chunksize=4) for y in x], "f8")
    np.save(os.environ["OUTDIR"] + "/surge_start.npy", R); R = R[(R[:, 3] >= 1609459200) & (R[:, 3] < 1796083200)]; rng = np.random.default_rng(6); pick = ok = both = tot = 0; rows = []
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
    for s in (0, 3, 15, 16, 31): X = R[(R[:, 0] == s) & (R[:, 1] == 0) & (R[:, 3] >= SP)]; print("  ", name(s, 0)[:36], len(X), f"{X[:,5].mean()*100:.0f}% · 저점의 {np.median(X[:,6]):.2f}배" if len(X) else "")
    print("   무작위", f"{C[0, True][:,5].mean()*100:.1f}%")


if __name__ == "__main__": main()
