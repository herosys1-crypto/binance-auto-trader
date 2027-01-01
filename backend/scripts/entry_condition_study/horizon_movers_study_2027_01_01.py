"""급등·급락 상위 N 종목 × 단기·중기·장기·초장기 × LONG·SHORT (2027-01-01 사장님 「단기 중기 장기 초장기 전략 … 급등 급락 종목 수를 정해서」).

사전등록(돌리기 전 고정 · 숫자는 Claude가 정함). 684종목 1시간봉 2021~2026-11. 4시간봉 마감마다 판단, 다음 1시간봉 시가 진입. 비용 왕복 0.2% + 실제 펀딩비.
 후보 = 24시간 거래대금 1천만 이상 중 24시간 변동 폭(절댓값) 상위 N = 10·20·40. 상장 60일 이상. 마감된 봉만 사용.
 신호(LONG 기준, SHORT 은 거울): 추세 = 4시간 MACD 막대>0·빠른 선>0 · 1일 MACD 막대>0 · 4시간 OBV>20평균, 이 네 개가 이번 봉에 처음 모두 맞음.
   꺾임 = 최근 3개 4시간봉 안에 7일 최저, 이번 봉 양봉이고 앞 봉 종가보다 높음. 눌림 = 1일 MACD 막대>0·종가>1일 20평균, 4시간 RSI6 이 30 아래에서 위로.
 기간: 단기 24시간 손절5/익절10 · 중기 7일 12/30 · 장기 30일 고점에서 25% 추적 · 초장기 90일 40% 추적.
 3(N)×3(신호)×2(방향)×4(기간)=72칸. 같은 종목 겹침 없음.
 고르기 2021~23: 기간×방향 8자리마다 100건 이상·평균>0 중 주 묶음 90% 하한이 가장 높은 칸. 확인 2024~26-11: 평균·하한>0, 5주 빼도>0, 5종목 빼도>0 모두면 통과.
 무작위 대조: 같은 후보·같은 기간에서 신호 없이 들어간 평균(N=20). 통과한 칸은 이걸로도 이겨야 한다. 주문 없음."""
import os, json, sys
import numpy as np
from concurrent.futures import ProcessPoolExecutor
from numpy.lib.stride_tricks import sliding_window_view as sw
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from big_win_short_funding_lib import fund
P = os.environ["PANEL"]; J = json.load(open(P + ".json")); T0 = J["t0"]; RK = os.environ["OUTDIR"] + "/hz_rank.npy"
NS = (10, 20, 40); SG = ("추세", "꺾임", "눌림", "무작위"); HZ = (("단기", 24, .05, .10), ("중기", 168, .12, .30), ("장기", 720, .25, 0), ("초장기", 2160, .40, 0))


def ema(x, n):
    a = 2 / (n + 1); y = np.empty(len(x)); e = x[0]
    for i, v in enumerate(x): e += a * (v - e); y[i] = e
    return y


def macd(c): f = ema(c, 12) - ema(c, 26); return f, f - ema(f, 9)
def rsi(c, n=6):
    d = np.diff(c, prepend=c[0]); u = np.maximum(d, 0); v = np.maximum(-d, 0); a = 1 / n; U = V = 0.; r = np.full(len(c), 50.)
    for i in range(len(c)):
        U += a * (u[i] - U); V += a * (v[i] - V); r[i] = 100 * U / (U + V) if U + V > 0 else 50
    return r
def sma(x, n): y = np.full(len(x), np.nan); y[n - 1:] = sw(x, n).mean(1); return y


def rank():
    p = np.load(P, mmap_mode="r"); n = len(p) // 4; c = np.asarray(p[3:n * 4:4, :, 3], "f8"); q = np.zeros((n, p.shape[1]))
    for k in range(4): q += np.nan_to_num(np.asarray(p[k:n * 4:4, :, 4], "f8"))
    cq = np.vstack([np.zeros(q.shape[1]), np.cumsum(q, 0)]); m = np.full(c.shape, np.nan); m[6:] = np.abs(c[6:] / c[:-6] - 1); v = np.zeros(c.shape); v[5:] = cq[6:] - cq[:-6]
    m = np.where(np.isfinite(m) & (v >= 1e7), m, -1); r = np.argsort(np.argsort(-m, 1), 1).astype("i2"); r[m < 0] = 9999; np.save(RK, r)


def job(j):
    x = np.asarray(np.load(P, mmap_mode="r")[:, j], "f8"); f = np.where(np.isfinite(x[:, 3]))[0]; off = -T0 % 24
    if len(f) < 24 * 62: return []
    a0 = max(0, (f[0] - off) // 24 * 24 + off); 
    if a0 < f[0]: a0 += 24
    x = x[a0:f[-1] + 1]; n = len(x) // 24 * 24; x = x[:n]; o, h, l, c, q = x.T; bad = ~np.isfinite(c); c = c[np.maximum.accumulate(np.where(bad, 0, np.arange(n)))]; o, h, l = (np.where(bad, c, z) for z in (o, h, l)); q = np.nan_to_num(q)
    if not np.isfinite(c[0]): return []
    O, C = o[::4], c[3::4]; H, L = h.reshape(-1, 4).max(1), l.reshape(-1, 4).min(1); Q = q.reshape(-1, 4).sum(1); D = c[23::24]; n4 = len(C)
    F4, M4 = macd(C); _, MD = macd(D); SD = sma(D, 20); ob = np.cumsum(np.sign(np.diff(C, prepend=C[0])) * Q / C); OM = sma(ob, 20); R = rsi(C); k = np.arange(n4); d = (k + 1) // 6 - 1; dd = np.maximum(d, 0)
    md, sd = MD[dd], SD[dd]; pv = lambda z: np.r_[z[0], z[:-1]]; h7 = np.full(n4, np.inf); l7 = np.full(n4, -np.inf); h7[41:] = sw(H, 42).max(1); l7[41:] = sw(L, 42).min(1); h3 = np.maximum(H, np.maximum(pv(H), pv(pv(H)))); l3 = np.minimum(L, np.minimum(pv(L), pv(pv(L))))
    sg = {}
    for s in (1, -1):
        t = (s * M4 > 0) & (s * F4 > 0) & (s * md > 0) & (s * (ob - OM) > 0); e = (l3 <= l7) if s > 0 else (h3 >= h7); r = R if s > 0 else 100 - R
        sg[0, s] = t & ~pv(t); sg[1, s] = e & (s * (C - O) > 0) & (s * (C - pv(C)) > 0); sg[2, s] = (s * md > 0) & (s * (C - sd) > 0) & (pv(r) < 30) & (r >= 30)
        sg[3, s] = ((k * 2654435761 + j * 40503) % 997) < 60
    b4 = (T0 * 0 + a0) // 4; rk = np.load(RK, mmap_mode="r"); lo = (np.arange(n4) * 4 + a0) // 4; rr = np.full(n4, 9999); g = lo < len(rk); rr[g] = rk[lo[g], j]; okk = (d >= 60) & ~bad[3::4]
    kf, rf = fund(J["syms"][j]); cf = np.r_[0, np.cumsum(rf)] if len(kf) else None; out = []; memo = {}
    def trade(i, s, z):
        if (i, s, z) in memo: return memo[i, s, z]
        _, T, sl, tp = HZ[z]; e = o[i]; hh, ll, oo = h[i:i + T], l[i:i + T], o[i:i + T]; u, w = (hh, ll) if s > 0 else (ll, hh)       # u=유리 w=불리
        if tp: stp = np.full(len(hh), e * (1 - s * sl))
        else:
            m = np.maximum.accumulate(u) if s > 0 else np.minimum.accumulate(u); stp = np.r_[e, np.maximum(m[:-1], e) if s > 0 else np.minimum(m[:-1], e)] * (1 - s * sl)
        a = np.flatnonzero(s * (w - stp) <= 0); x1 = a[0] if len(a) else 10 ** 9; x2 = 10 ** 9
        if tp: b = np.flatnonzero(s * (u - e * (1 + s * tp)) >= 0); x2 = b[0] if len(b) else 10 ** 9
        if x1 <= x2 and x1 < 10 ** 9: m = x1; px = stp[m] if s * (oo[m] - stp[m]) > 0 else oo[m]
        elif x2 < 10 ** 9: m = x2; px = e * (1 + s * tp)
        else: m = len(hh) - 1; px = c[i + m]
        r = s * (px / e - 1) - .002
        if cf is not None: A, B = np.searchsorted(kf, [T0 + a0 + i + 1, T0 + a0 + i + m + 1]); r -= s * (cf[B] - cf[A])
        memo[i, s, z] = (r, i + m); return memo[i, s, z]
    for (g, s), v in sg.items():
        for ni, N in enumerate(NS):
            if g == 3 and N != 20: continue
            E = np.flatnonzero(v & okk & (rr < N)) * 4 + 4; E = E[E < n - 1]
            for z in range(4):
                fr = -1
                for i in E:
                    if i <= fr: continue
                    r, fr = trade(i, s, z); out.append((g, s, N, z, j, (T0 + a0 + i) * 3600, (T0 + a0 + fr) * 3600, r))
    return out


def stat(V, rng=np.random.default_rng(5)):
    if len(V) < 30: return None
    r = V[:, 7] * 100; u, z = np.unique(V[:, 5] // 604800, return_inverse=True); A, B = np.bincount(z, r), np.bincount(z); ix = rng.integers(0, len(u), (2000, len(u))); lo = np.quantile(A[ix].sum(1) / B[ix].sum(1), .1)
    w = r[~np.isin(z, np.argsort(-A)[:5])].mean() if len(u) > 5 else -9; uu, zz = np.unique(V[:, 4], return_inverse=True); AA = np.bincount(zz, r); s5 = r[~np.isin(zz, np.argsort(-AA)[:5])].mean() if len(uu) > 5 else -9
    return len(r), r.mean(), lo, w, s5, (r > 0).mean() * 100


def main():
    rank()
    with ProcessPoolExecutor(6) as ex: R = np.array([y for x in ex.map(job, range(len(J["syms"])), chunksize=6) for y in x], "f8")
    np.save(os.environ["OUTDIR"] + "/hz_trades.npy", R); R = R[(R[:, 5] >= 1609459200) & (R[:, 5] < 1796083200)]; A, B = R[R[:, 5] < 1704067200], R[R[:, 5] >= 1704067200]
    sh = lambda q: "  -" if q is None else f"{q[0]:5d}건 {q[1]:+6.2f}% 하한{q[2]:+6.2f} 5주빼면{q[3]:+6.2f} 5종목빼면{q[4]:+6.2f} 이김{q[5]:.0f}%"
    for z in range(4):
        for s in (1, -1):
            T = []
            for g in range(4):
                for N in NS:
                    f = lambda X: X[(X[:, 0] == g) & (X[:, 1] == s) & (X[:, 2] == N) & (X[:, 3] == z)]
                    a, b = stat(f(A)), stat(f(B)); 
                    if a or b: T.append((g, N, a, b)); print(HZ[z][0], "LONG " if s > 0 else "SHORT", SG[g], f"상위{N}", "|", sh(a), "|", sh(b))
            K = [t for t in T if t[0] < 3 and t[2] and t[2][0] >= 100 and t[2][1] > 0]; rd = [t for t in T if t[0] == 3]
            if not K: print("★", HZ[z][0], s, "고를 칸 없음"); continue
            t = max(K, key=lambda t: t[2][2]); b = t[3]; ok = b and min(b[1:5]) > 0 and b[1] > rd[0][3][1]; print("★", HZ[z][0], "LONG" if s > 0 else "SHORT", "고름", SG[t[0]], f"상위{t[1]}", "→ 확인", sh(b), "→", "통과" if ok else "탈락")


if __name__ == "__main__": main()
