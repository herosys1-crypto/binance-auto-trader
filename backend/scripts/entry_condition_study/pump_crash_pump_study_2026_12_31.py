"""급등 → 급락 → 재급등 에서 LONG 과 SHORT (2026-12-31 사장님 「지금과 같은 급등과 급락후 급등 패턴을 … 분석해서 롱과 숏으로 들어가는 로직을 만들어줘」).

사전등록(돌리기 전 고정 · Claude가 정함). 684종목 · 4시간봉 · 24시간 거래대금 1천만 USDT 이상.
 바탕: 7일 저가에서 고점까지 M배(2·3) 급등 → 고점 뒤 K(30·40%) 넘게 급락. 고점 뒤 7일 안만 본다.
 LONG 자리: E1 급락 저점에서 종가 +30% · E2 종가가 고점의 80% 를 되찾음 · E3 종가가 고점을 넘음 / OBV: 전체 · 버팀(되돌림 25% 미만)
   청산: X1 최고 종가에서 20% 내려오면(처음 손절 20%) · X2 35% 내려오면(처음 손절 25%) · X3 익절 +30%·손절 −15%          → 72칸
 SHORT 자리: F1 반등 고점이 고점의 80% 아래에서 다시 12% 꺾임 · F2 반등 고점이 80~100%(쌍봉)에서 12% 꺾임 / OBV: 전체 · 무너짐(50% 이상)
   손절 = 반등 고점 2% 위(최대 40%). 청산: Y1 7일 보유 · Y2 급락 저점에서 익절 · Y3 최저 종가에서 25% 오르면                 → 48칸
 진입 = 다음 4시간봉 시가 · 최장 14일(Y1 7일) · 같은 봉이면 손절 먼저 · 비용 0.14% · 실제 펀딩.
 고르기 2021~2023 에서 40건 이상 중 평균 상위 3칸(방향마다). 확인 2024~2026-11.
 쓸 만함 = 확인에서 평균 > 0 이고 월 묶음 90% 하한 > 0 · 해마다 이익 · 가장 좋은 3개월 빼도 이익 · 40건 이상.
주문 없음 · 연구 전용."""
import concurrent.futures as cf, json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
S0, S1, S2 = 1609459200, 1704067200, 1796083200


def job(a):
    import last_peak_study_2026_12_31 as X
    j, s, t0 = a; o, h, l, c, q, ok = X.bars4(j, t0)
    if ok.sum() < 200: return []
    f = np.where(ok)[0]; a0, z0 = f[0], f[-1] + 1; o, h, l, c, q, ok = (x[a0:z0] for x in (o, h, l, c, q, ok)); t = t0 + np.arange(a0, z0) * 14400; g = c[np.maximum.accumulate(np.where(np.isfinite(c), np.arange(len(c)), 0))]; o, h, l, c = (np.where(np.isfinite(x), x, g) for x in (o, h, l, c)); q = np.nan_to_num(q); n = len(c)
    if n < 60: return []
    W = np.lib.stride_tricks.sliding_window_view; hh7, ll7 = W(h, 43).max(1), W(l, 43).min(1); ps = np.where((h[42:] >= hh7) & (h[42:] >= 2 * ll7))[0] + 42; kf, rf = X.fund(s) if len(ps) else ((), ()); v = np.sign(np.diff(c, prepend=c[0])) * q / c; q24 = np.convolve(q, np.ones(6))[:n]; R = []
    fd = lambda i, k: rf[slice(*np.searchsorted(kf, [t[i + 1] // 3600 + 1, t[k] // 3600 + 5]))].sum() if len(kf) else 0.

    def go(i, sd, xs, ref=None, low=None):
        out = []; e = o[i + 1]
        for x in xs:
            m = min(n - 1, i + (42 if x == "Y1" else 84)); r = None; best = e
            if sd > 0:
                st = e * {"X1": .8, "X2": .75, "X3": .85}[x]; tr = {"X1": .2, "X2": .35}.get(x)
                for k in range(i + 1, m + 1):
                    if l[k] <= st: r = min(st, o[k]) / e - 1; break
                    if x == "X3" and h[k] >= 1.3 * e: r = .3; break
                    if tr: best = max(best, c[k]); st = max(st, best * (1 - tr))
                if r is None: k = m; r = c[k] / e - 1
            else:
                st = min(ref * 1.02, e * 1.4)
                if st <= e: return []
                for k in range(i + 1, m + 1):
                    if h[k] >= st: r = 1 - max(st, o[k]) / e; break
                    if x == "Y2" and low < e and l[k] <= low: r = 1 - min(low, o[k]) / e; break
                    if x == "Y3": best = min(best, c[k]); st = min(st, best * 1.25)
                if r is None: k = m; r = 1 - c[k] / e
            out.append((x, r - .0014 - sd * fd(i, k)))
        return out
    for p in ps:
        if not ok[p - 42:p + 1].all(): continue
        a = p - 42 + int(np.argmin(l[p - 42:p + 1])); M = h[p] / l[a]; pk = h[p]; lo, kl = c[p], p; done = set(); hb = 0.
        for i in range(p + 1, min(n - 1, p + 43)):
            new = l[i] < lo
            if new: lo, kl, hb = l[i], i, 0.
            else: hb = max(hb, h[i])
            for K in (.3, .4):
                if lo > (1 - K) * pk or i <= kl: continue
                ev = []
                if c[i] > 1.3 * lo: ev.append(("E1", 1))
                if c[i] > .8 * pk: ev.append(("E2", 1))
                if c[i] > pk: ev.append(("E3", 1))
                if hb > 1.3 * lo and hb <= pk and c[i] < .88 * hb: ev.append(("F1" if hb < .8 * pk else "F2", -1))
                for z, sd in ev:
                    if (z, K) in done: continue
                    done.add((z, K))
                    if q24[i] < 1e7 or not S0 <= t[i] < S2 - 14 * 86400 or not ok[i]: continue
                    ob = np.cumsum(v[a + 1:i + 1]); mx = max(ob.max(), 0); d = (mx - ob[-1]) / mx if mx > 0 else 1.
                    for x, r in go(i, sd, ("X1", "X2", "X3") if sd > 0 else ("Y1", "Y2", "Y3"), hb, lo): R.append((z, K, M, d, x, int(t[i]), r, s))
            if h[i] > pk: break
    return R


def show(nm, w, rng):
    m = np.array([x[5] // 2629800 for x in w]); r = np.array([x[6] for x in w]); y = np.array([x[5] for x in w]); u, z = np.unique(m, return_inverse=True); A, B = np.bincount(z, r), np.bincount(z); ix = rng.integers(0, len(u), (3000, len(u))); lo = np.quantile(A[ix].sum(1) / B[ix].sum(1), .05); kp = ~np.isin(z, np.argsort(-A)[:3])
    yy = [r[(y >= a) & (y < b)].mean() if ((y >= a) & (y < b)).any() else 0 for a, b in ((S1, 1735689600), (1735689600, 1767225600), (1767225600, 9e9))]; ok = [r.mean() > 0 and lo > 0, min(yy) > 0, r[kp].mean() > 0, len(r) >= 40]
    return f"{len(r)}건 승률 {(r>0).mean()*100:.0f}% 평균 {r.mean()*100:+.1f}%(하한 {lo*100:+.1f}) 이길때 {r[r>0].mean()*100:+.0f}% 질때 {r[r<=0].mean()*100:+.0f}% 해마다 {'/'.join(f'{v*100:+.1f}' for v in yy)} 3개월 빼면 {r[kp].mean()*100:+.1f} {[int(v) for v in ok]}{' 통과' if all(ok) else ''}"


if __name__ == "__main__":
    J = json.load(open(os.environ["PANEL"] + ".json")); R = []
    with cf.ProcessPoolExecutor(6) as ex:
        for x in ex.map(job, [(j, s, J["t0"] * 3600) for j, s in enumerate(J["syms"])], chunksize=8): R += x
    rng = np.random.default_rng(1); json.dump(R, open(os.path.join(os.environ["OUTDIR"], "pcp.json"), "w"))
    for sd, zs, xs, obs in (("LONG", ("E1", "E2", "E3"), ("X1", "X2", "X3"), (("전체", -9, 99), ("버팀", -9, .25))), ("SHORT", ("F1", "F2"), ("Y1", "Y2", "Y3"), (("전체", -9, 99), ("무너짐", .5, 99)))):
        T = []
        for z in zs:
            for K in (.3, .4):
                for M in (2, 3):
                    for x in xs:
                        for on, a, b in obs:
                            w = [r for r in R if r[0] == z and r[1] == K and r[2] >= M and r[4] == x and a <= r[3] < b]; s = [r[6] for r in w if r[5] < S1]; f = [r for r in w if r[5] >= S1]
                            if len(s) >= 40 and len(f) >= 10: T.append((np.mean(s), len(s), f"{z} {M}배 급락{K:.0%} OBV{on} {x}", f))
        T.sort(key=lambda x: -x[0]); cv = [np.mean([r[6] for r in x[3]]) for x in T]; print(f"== {sd} 칸 {len(T)} · 고르기 이익 {sum(x[0]>0 for x in T)} · 확인 이익 {sum(v>0 for v in cv)} · 상관 {np.corrcoef([x[0] for x in T], cv)[0,1]:.2f}")
        for k, (g, ns, nm, f) in enumerate(T[:6]): print(f" {'★' if k < 3 else ' '}{nm}: 고르기 {ns}건 {g*100:+.1f}% → {show(nm, f, rng)}")
