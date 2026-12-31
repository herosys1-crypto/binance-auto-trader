"""4시간 = 중기 방향 · 15분 = 단기 최고점·최저점 (2026-12-31 사장님 「15분 차트와 보조지표는 단기 최고점과 최전을 확인하고 4시간 차트와 보조지표는 중기 상승과 하락을 판단하는 기준으로 롱과 숏을 활용하는 자동매매」).

사전등록(돌리기 전 고정 · Claude가 정함). 종목 = 달마다 「지난달」 거래대금 상위 40(상장폐지 포함 · 미래를 안 봄). 2021-01~2026-11.
 4시간 방향(마감된 봉만): T1 EMA20>EMA50 이고 종가>EMA50 · T2 MACD 막대>0, RSI14>50, 종가>EMA200 · T3 OBV>OBV 의 EMA20 이고 EMA20>EMA50. 하락은 정반대. 상승이면 LONG 만, 하락이면 SHORT 만.
 15분 최저점(LONG · SHORT 은 정반대): S1 RSI14 가 30 아래였다가 위로 · S2 볼린저(20,2) 아래로 마감했다가 안으로 · S3 16시간 새 저점인데 RSI 는 앞 저점보다 5 높고 첫 양봉 · S4 2시간 안에 S1~S3 둘 이상
 진입 = 다음 15분봉 시가. 손절 = 최근 2시간 저점 0.3% 아래(거리 0.5~6%, 넘으면 안 들어감).
 나가기: X1 손절폭 2배 익절 · X2 15분 최고점(RSI 70 위였다가 아래로)에서 나감 · X3 4시간 방향이 꺾이면 나감. 최장 5일. 같은 봉이면 손절 먼저.
 비용 왕복 0.14% + 실제 펀딩. 한 종목에 한 번에 하나 · 계좌는 동시 10종목, 한 종목에 원금의 10%(1배).
 고르기 2021~23: 36칸(LONG+SHORT 합친 것) 중 건당 평균 1등 → 확인 2024~26-11.
 쓸 만함 = 확인에서 ① 건당 평균 > 0 ② 월 묶음 90% 하한 > 0 ③ 2024·25·26 모두 이익 ④ 방향을 안 볼 때(T0)보다 좋음 ⑤ 계좌 수익 > 0 이고 낙폭 30% 이하.
주문 없음 · 연구 전용. 실행: fetch | run  (PANEL OUTDIR)"""
import concurrent.futures as cf, datetime as dt, json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mtf_4h_15m_study_2026_12_31 as M
OUT = os.environ["OUTDIR"]; UN = os.path.join(OUT, "t4_un.json"); S1 = 1704067200; TOP = 40; SG, TR, EX = ("S1", "S2", "S3", "S4"), ("T1", "T2", "T3"), ("X1", "X2", "X3")
MS = [f"{y}-{m:02d}" for y in range(2020, 2027) for m in range(1, 13)]; MS = MS[MS.index("2020-11"):MS.index("2026-11") + 1]
ts = lambda m: int(dt.datetime.strptime(m, "%Y-%m").replace(tzinfo=dt.timezone.utc).timestamp())


def universe():
    import newpeak_ladder_study_2026_12_27 as P
    J = json.load(open(os.environ["PANEL"] + ".json")); A = np.load(os.environ["PANEL"], mmap_mode="r"); q = np.nan_to_num(np.array(A[:, :, 4], "f4")); U = {}
    for a, b in zip(MS[1:], MS[2:] + ["2026-12"]):
        p = MS[MS.index(a) - 1]; i, k = ts(p) // 3600 - J["t0"], ts(a) // 3600 - J["t0"]; v = q[i:k].sum(0)
        for s in [J["syms"][j] for j in np.argsort(-v) if v[j] > 0 and J["syms"][j] not in P.NON][:TOP]: U.setdefault(s, []).append(a)
    json.dump(U, open(UN, "w")); return U


def fetch():
    os.makedirs(M.C15, exist_ok=True); U = universe(); need = sorted({(s, x) for s, m in U.items() for a in m for x in (a, MS[MS.index(a) - 1])})
    with cf.ThreadPoolExecutor(12) as ex: R = list(ex.map(M.get, need))
    print("종목", len(U), "파일", len(need), {k: R.count(k) for k in set(R)})


def job(a):
    import last_peak_study_2026_12_31 as X
    from scipy.signal import lfilter
    s, months, t0, j = a
    def ema(x, n): a = 2 / (n + 1); return lfilter([a], [1, a - 1], x, zi=[x[0] * (1 - a)])[0]
    def rsi(c): d = np.diff(c, prepend=c[0]); g, b = ema(np.maximum(d, 0), 27), ema(np.maximum(-d, 0), 27); return 100 - 100 / (1 + g / np.maximum(b, 1e-15))
    o, h, l, c, q, ok = X.bars4(j, t0); f = np.where(ok)[0]
    if len(f) < 60: return None
    z0, z1 = f[0], f[-1] + 1; c4 = c[z0:z1]; c4 = c4[np.maximum.accumulate(np.where(np.isfinite(c4), np.arange(len(c4)), 0))]; q4 = np.nan_to_num(q[z0:z1]); t4 = t0 + (np.arange(z0, z1) + 1) * 14400
    e20, e50, e200 = (ema(c4, n) for n in (20, 50, 200)); mc = ema(c4, 12) - ema(c4, 26); hs = mc - ema(mc, 9); r4 = rsi(c4); ob = np.cumsum(np.sign(np.diff(c4, prepend=c4[0])) * q4 / c4); oe = ema(ob, 20)
    D = np.stack([np.where((e20 > e50) & (c4 > e50), 1, np.where((e20 < e50) & (c4 < e50), -1, 0)), np.where((hs > 0) & (r4 > 50) & (c4 > e200), 1, np.where((hs < 0) & (r4 < 50) & (c4 < e200), -1, 0)), np.where((ob > oe) & (e20 > e50), 1, np.where((ob < oe) & (e20 < e50), -1, 0))]); D[:, :60] = 0
    kf, rf = X.fund(s); cum = np.r_[0, np.cumsum(rf)] if len(kf) else None; R = []; need = sorted({x for m in months for x in (m, MS[MS.index(m) - 1])}); P = [np.load(p) for m in need if os.path.exists(p := os.path.join(M.C15, f"{s}-{m}.npy"))]
    if not P: return None
    r = np.concatenate(P); r = r[np.argsort(r[:, 0])]; tt = (r[:, 0] / 1000).astype("i8"); cut = np.r_[0, np.where(np.diff(tt) != 900)[0] + 1, len(tt)]; inu = np.zeros(len(tt), bool)
    for m in months: a_ = ts(m); inu |= (tt >= a_) & (tt < ts(m) + (32 * 86400 if False else (dt.datetime(int(m[:4]) + (m[5:] == "12"), int(m[5:]) % 12 + 1, 1, tzinfo=dt.timezone.utc).timestamp() - a_)))
    for a_, b_ in zip(cut, cut[1:]):
        if b_ - a_ < 700: continue
        t = tt[a_:b_]; O, Hh, Ll, C = r[a_:b_, 1:5].T; iu = inu[a_:b_]; n = len(t); w = np.searchsorted(t4, t + 900, "right") - 1; dr = np.where(w >= 0, D[:, np.maximum(w, 0)], 0)
        for sd in (1, -1):
            o, h, l, c = (O, Hh, Ll, C) if sd > 0 else (-O, -Ll, -Hh, -C)                     # SHORT = 뒤집은 차트의 LONG(차이만 쓰므로 부호만)
            rs = rsi(c); SW = np.lib.stride_tricks.sliding_window_view; m20 = np.r_[np.full(19, np.nan), SW(c, 20).mean(1)]; sdv = np.r_[np.full(19, np.nan), SW(c, 20).std(1)]; lo = m20 - 2 * sdv; up = c > np.r_[c[0], c[:-1]]
            s1 = np.r_[False, (rs[:-1] < 30) & (rs[1:] >= 30)]; s2 = np.r_[False, (c[:-1] < lo[:-1]) & (c[1:] >= lo[1:])]; s3 = np.zeros(n, bool); mn = np.r_[np.full(63, -np.inf), SW(l, 64).min(1)]
            for i in np.where(l <= mn)[0]:
                if i < 80 or i + 9 >= n: continue
                p = i - 64 + int(np.argmin(l[i - 64:i - 7]))
                if rs[i] > rs[p] + 5:
                    k = next((k for k in range(i, i + 5) if c[k] > o[k] and up[k] and l[k] >= l[i]), None)
                    if k is not None: s3[k] = True
            rec = sum(np.convolve(x, np.ones(9))[:n] > 0 for x in (s1, s2, s3)); any_ = s1 | s2 | s3; s4 = any_ & (rec >= 2); ot = np.r_[False, (rs[:-1] > 70) & (rs[1:] <= 70)]; lw = np.r_[np.full(8, np.nan), SW(l, 9).min(1)]
            for i in np.where(any_ & iu)[0]:
                if i < 200 or i + 482 >= n: continue
                en = O[i + 1]; st = lw[i] - .003 * abs(lw[i]); ds = (o[i + 1] - st) / en
                if ds > .06 or ds <= 0: continue
                ds = max(ds, .005); st = o[i + 1] - ds * en; e = i + 481; k0 = i + 1; b = np.where(l[k0:e] <= st)[0]; ks = k0 + b[0] if len(b) else e
                def fin(k, px): fd = (cum[np.searchsorted(kf, (t[k] + 899) // 3600, "right")] - cum[np.searchsorted(kf, t[k0] // 3600 + 1)]) if cum is not None else 0.; return (px - o[k0]) / en - .0014 - sd * fd
                sv = fin(ks, min(st, o[ks])) if ks < e else None; res = []
                b = np.where(h[k0:ks + 1] >= o[k0] + 2 * ds * en)[0]; kt = k0 + b[0] if len(b) else e; res.append((ks, sv) if ks <= kt and ks < e else (kt, fin(kt, o[k0] + 2 * ds * en)) if kt < e else (e - 1, fin(e - 1, c[e - 1])))
                flips = [ot[k0:e]] + [dr[x, k0:e] != sd for x in range(3)]
                for y in flips:
                    b = np.where(y)[0]; k = k0 + b[0] if len(b) else e - 1; res.append((ks, sv) if ks <= k and ks < e else (k, fin(k, o[k + 1])))
                fl = s1[i] + 2 * s2[i] + 4 * s3[i] + 8 * s4[i]; dd = sum((dr[x, i] == sd) << x for x in range(3))
                R.append((j, sd, t[k0], fl, dd, *(v for k, x in res for v in (t[k] + 900, x))))
    return np.array(R, "f8") if R else None


def pick(A, sg, tr, ex):
    """칸 하나 — (종목, 방향, 들어간 시각, 나간 시각, 손익). 한 종목에 한 번에 하나."""
    w = (A[:, 3].astype(int) >> sg & 1) > 0
    if tr is not None: w &= (A[:, 4].astype(int) >> tr & 1) > 0
    e = ex if ex < 2 else 2 + (tr if tr is not None else 0); B = A[w][:, [0, 1, 2, 5 + 2 * e, 6 + 2 * e]]; B = B[np.lexsort((B[:, 2], B[:, 0]))]; keep = []; cj, fr = -1, 0
    for i, (j, _, a, b) in enumerate(B[:, :4].tolist()):
        if j != cj: cj, fr = j, 0
        if a >= fr: keep.append(i); fr = b
    B = B[keep]; return B[np.argsort(B[:, 2], kind="stable")]


def acct(B, n=10):
    act, out = [], []
    for a, b, r in B[:, 2:5].tolist():
        act = [x for x in act if x > a]
        if len(act) < n: act.append(b); out.append((b, r / n))
    if not out: return 0, 0, 0
    out.sort(); e = np.cumprod(1 + np.array([x[1] for x in out])); p = np.maximum.accumulate(np.r_[1, e]); yrs = (out[-1][0] - out[0][0]) / 31557600; return e[-1] ** (1 / yrs) - 1, (1 - np.r_[1, e] / p).max(), len(out)


def stat(B, rng):
    r, y = B[:, 4], B[:, 2]; u, z = np.unique(y // 2629800, return_inverse=True); a, b = np.bincount(z, r), np.bincount(z); ix = rng.integers(0, len(u), (3000, len(u))); return r.mean() * 100, np.quantile(a[ix].sum(1) / b[ix].sum(1), .05) * 100, [r[(y >= p) & (y < q)].mean() * 100 for p, q in ((S1, 1735689600), (1735689600, 1767225600), (1767225600, 9e9))]


def cell(k):
    A = np.load(os.path.join(OUT, "t4_r.npy"), mmap_mode="r"); B = pick(np.asarray(A), *k); s = B[B[:, 2] < S1]; f = B[B[:, 2] >= S1]; return k, len(s), s[:, 4].mean() * 100, acct(s), len(f), stat(f, np.random.default_rng(1)), acct(f), (f[:, 4] > 0).mean() * 100, [f[f[:, 1] == d, 4].mean() * 100 for d in (1, -1)]


def run():
    J = json.load(open(os.environ["PANEL"] + ".json")); U = json.load(open(UN))
    with cf.ProcessPoolExecutor(6) as ex:
        R = [x for x in ex.map(job, [(s, m, J["t0"] * 3600, J["syms"].index(s)) for s, m in U.items()], chunksize=4) if x is not None]
        A = np.concatenate(R); np.save(os.path.join(OUT, "t4_r.npy"), A); print("신호", len(A), "종목", len(R)); T = list(ex.map(cell, [(a, b, c) for a in range(4) for b in (0, 1, 2, None) for c in range(3)]))
    base = {(k[0], k[2]): x for k, *x in T if k[1] is None}; T = sorted((x for x in T if x[0][1] is not None), key=lambda x: -x[2]); print(f"36칸 · 고르기 이익 {sum(x[2]>0 for x in T)} · 확인 이익 {sum(x[5][0]>0 for x in T)} · 상관 {np.corrcoef([x[2] for x in T],[x[5][0] for x in T])[0,1]:.2f} · 방향 볼 때가 안 볼 때보다 나은 칸 {sum(x[5][0]>base[x[0][0],x[0][2]][4][0] for x in T)}")
    for i, (k, ns, ms, as_, nf, (m, lo, yy), af, wr, sd) in enumerate(T):
        b = base[k[0], k[2]][4][0]; ok = [m > 0, lo > 0, min(yy) > 0, m > b, af[0] > 0 and af[1] <= .3]
        if i < 8 or sum(ok) >= 4: print(f"{'★' if i == 0 else ' '}{SG[k[0]]} {TR[k[1]]} {EX[k[2]]}: 고르기 {ns}건 {ms:+.3f}% 계좌 연 {as_[0]*100:+.0f}% → 확인 {nf}건 승률 {wr:.0f}% {m:+.3f}%(하한 {lo:+.3f}) L {sd[0]:+.3f} S {sd[1]:+.3f} 해마다 {'/'.join(f'{v:+.3f}' for v in yy)} 방향무시 {b:+.3f} 계좌 연 {af[0]*100:+.0f}% 낙폭 {af[1]*100:.0f}% {[int(v) for v in ok]}{' 통과' if all(ok) else ''}")


if __name__ == "__main__": {"fetch": fetch, "run": run}[sys.argv[1]]()
