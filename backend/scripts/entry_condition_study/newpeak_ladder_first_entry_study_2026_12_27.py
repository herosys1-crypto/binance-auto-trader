"""사다리 1단계를 1번(Fix 498)·3번(Fix 548) 신호가 나오기 전 고점에서 (2026-12-27 사장님 「첫진입을 fix 498.548의 진입로직이 나오기전 고전에서 첫진을 하고 싶어」, 「고전」=고점으로 읽음).

3번은 1번 신호 뒤에만 나오므로 「1번 신호 전」이면 둘 다의 앞이다. 1번 신호 = 48시간 2배 · 밴드폭 1.0 · RSI6 80 · 7일 고점 근처(여기까지 「준비」) + 4시간봉 음봉 마감.
사전등록(결과 보기 전 커밋, 숫자는 Claude가 정함). 2~4단계·손절 25%·익절·비용·펀딩은 Fix 600 그대로(간격 25%). 1단계만 바꾼다. 모두 24h 거래대금 1천만 달러↑:
 V0 지금(24h +20% · 7일 최고 · 4시간봉 꺾임)   V1 1번 신호 그 자리(비교용)   V2 준비되면 바로(꺾임 안 기다림)
 V3 준비 + 1시간봉 꺾임(최근 3시간 고가 = 7일 최고, 음봉, 직전 종가 아래)   V4 약한 준비(48시간 1.5배 · 폭 0.7 · RSI 80) + 1시간봉 꺾임   V5 24h +20% + 1시간봉 꺾임
「지금보다 낫다」 = 두 기간 모두 순환당 평균과 1종목 가운데 합이 V0 보다 크고 2024~ 낙폭 가운데 값이 더 크지 않음. 「수익 확인」 = 두 기간 모두 90% 하한 > 0. 같이 봄: 1단계만의 승률·평균, 1번 신호보다 먼저 들어간 비율과 가격.
⚠️ 두 기간 다 여러 번 본 자료다."""
import concurrent.futures as cf, json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import newpeak_ladder_study_2026_12_27 as P
from newpeak_ladder_gap_study_2026_12_27 import book1
FEE, N, SL, GAP = P.FEE, P.LAD, .25, .25; V = ["V0 지금", "V1 1번 신호 자리", "V2 준비되면 바로", "V3 준비+1h 꺾임", "V4 약한준비+1h 꺾임", "V5 +20%+1h 꺾임"]


def cycle(o, h, l, c, f, B, t):
    n = len(c); st = 0; q = av = real = worst = 0.0; t0 = t; last = t; ref = np.nanmax(h[t - 168:t]); nw = -1.0; nwi = 0; px = c[t - 1]; go = True; nan = 0; le = None; T = 0; first = None; e0 = None
    while t < n:
        if go and np.isfinite(o[t]):
            a = N[st]; av = (q * av + a) / (q + a / o[t]) if q else o[t]; q += a / o[t]; real -= a * FEE; st += 1; last = t; go = False; ref = max(ref, nw); nw = -1.0; le = o[t]; e0 = e0 or le
            T = av * (1 - min(.6, max(.2, -real / (q * av) + .1)))
        if np.isfinite(c[t]):
            nan = 0; px = c[t]
            if q:
                out = None; X = av * (1 + SL); w = False
                if h[t] >= X:
                    out = max(X, o[t])
                elif l[t] <= T:
                    out = min(T, o[t]); w = True
                elif t - last >= 1440:
                    out = c[t]; w = out < av
                real += q * c[t] * f[t]; worst = min(worst, real + q * (av - (out if out else h[t])))
                if out:
                    real += q * (av - out) - q * out * FEE; q = 0.0; first = real if first is None else first
                    if st == 4 or w:
                        break
        else:
            nan += 1
            if nan >= 72:
                real += q * (av - px) - q * px * FEE; q = 0.0; break
        if t % 4 == 3 and st < 4 and le:
            k = t // 4
            if B["ok"][k]:
                if B["h"][k] > max(ref, nw):
                    nw = B["h"][k]; nwi = k
                go = nw > 0 and k - nwi <= 2 and bool(B["rev"][k]) and c[t] >= le * (1 + GAP)
            if not q and not go and t - max(last, nwi * 4 if nw > 0 else 0) >= 720:
                break
        t += 1
    if q:
        real += q * (av - px) - q * px * FEE
    return t0, min(t, n - 1), real, min(worst, real), st, real if first is None else first, e0


def signals(o, h, l, c, v):
    n = len(c); m = n // 4; fin = np.isfinite(c); g4 = lambda z: z.reshape(-1, 4); ok = fin.reshape(-1, 4).all(1); O, C = g4(o)[:, 0], g4(c)[:, 3]
    hi = np.where(ok, g4(h).max(1), np.nan); lo = np.where(ok, g4(l).min(1), np.nan); qv = np.nan_to_num(g4(v)).sum(1); rev = np.zeros(m, bool); rev[1:] = ok[1:] & ok[:-1] & (C[1:] < O[1:]) & (C[1:] < C[:-1])
    B = {"ok": ok, "h": np.where(ok, hi, -1), "rev": rev}; W = np.lib.stride_tricks.sliding_window_view
    good = np.zeros(m, bool); good[42:] = W(ok, 43).all(1); q24 = np.convolve(qv, np.ones(6))[:m]
    rsi = np.zeros(m); g = d = 0.0; k = 0
    for i in range(1, m):
        if not (ok[i] and ok[i - 1]):
            g = d = 0.0; k = 0; continue
        ch = C[i] - C[i - 1]; k += 1; a = 1 / 6
        g, d = (g + max(ch, 0) * a, d + max(-ch, 0) * a) if k <= 6 else ((g * 5 + max(ch, 0)) / 6, (d * 5 + max(-ch, 0)) / 6)
        rsi[i] = 0 if k < 6 else 100.0 if d == 0 else 100 - 100 / (1 + g / d)
    w20 = W(C, 20); width = np.zeros(m); width[19:] = 4 * w20.std(1) / w20.mean(1); r3 = np.zeros(m); r3[2:] = W(rsi, 3).max(1); rise = np.zeros(m); rise[12:] = C[12:] / C[:-12]
    h42 = np.full(m, np.inf); h42[41:] = W(hi, 42).max(1); h3 = np.zeros(m); h3[2:] = W(hi, 3).max(1); near = h3 >= h42
    pre = lambda r, wd: good & near & (rise >= r) & (width >= wd) & (r3 >= 80) & (q24 >= 1e7)
    p1, p2 = pre(2.0, 1.0), pre(1.5, .7); h43 = np.full(m, np.inf); h43[42:] = W(hi, 43).max(1)
    surge4 = np.zeros(m, bool); l7 = {}
    for i in np.where(rev & good & (q24 >= 1e7) & (h3 >= h43))[0]:
        pk = i - 2 + int(np.argmax(hi[i - 2:i + 1])); surge4[i] = hi[pk] / lo[max(0, pk - 6):pk + 1].min() - 1 >= .2
    peak = np.zeros(m, bool); h4 = np.zeros(m); h4[3:] = W(hi, 4).max(1); peak[1:] = p1[:-1] & rev[1:]; peak &= good & (h4 >= h43)
    H168 = np.full(n, np.inf); hh = np.where(fin, h, np.nan); H168[167:] = W(hh, 168).max(1); H3 = np.zeros(n); H3[2:] = W(hh, 3).max(1); turn = np.zeros(n, bool); turn[1:] = (c[1:] < o[1:]) & (c[1:] < c[:-1]); turn &= H3 >= H168
    L30 = np.full(n, np.inf); L30[29:] = W(np.where(fin, l, np.nan), 30).min(1); prev = np.maximum(np.arange(n) // 4 - 1, 0); q1 = np.convolve(np.nan_to_num(v), np.ones(24))[:n]
    e4 = lambda b: np.where(b)[0] * 4 + 4; e1 = lambda b: np.where(b)[0] + 1
    return B, [e4(surge4), e4(peak), e4(p1), e1(turn & p1[prev]), e1(turn & p2[prev]), e1(turn & (H3 / L30 >= 1.2) & (q1 >= 1e7))]


def job(a):
    j, s, t0 = a; A = np.load(os.environ["PANEL"], mmap_mode="r"); n = len(A) // 4 * 4; x = np.array(A[:n, j], "f8"); o, h, l, c, v = x.T
    if s in P.NON or np.isfinite(c).sum() < 200:
        return [], []
    f = np.zeros(n); p = os.path.join(P.D, "cache_funding_full", s + ".json")
    for ms, r in (json.load(open(p)) if os.path.exists(p) else []):
        k = round(ms / 3_600_000) - t0 - 1
        if 0 <= k < n:
            f[k] += r
    B, E = signals(o, h, l, c, v); R = []; Q = []; cyc = []
    for vi, e in enumerate(E):
        free = -1; me = []
        for t in e:
            if 200 < t < n and t > free and np.isfinite(o[t]):
                z = cycle(o, h, l, c, f, B, int(t)); free = z[1]; me.append(z); R.append((vi, "L", j, *z))
        cyc.append(me)
    lastp = -999
    for t in E[1]:                                  # 급등 하나(10일)에 첫 1번 신호만
        if t < n and np.isfinite(o[t]) and t - lastp > 240:
            lastp = t; pk = np.nanmax(h[max(0, t - 168):min(n, t + 120)]); Q.append((int(t), [next(((z[6] / o[t] - 1, t - z[0], z[4]) for z in reversed(me) if t - 120 <= z[0] < t), None) for me in cyc], o[t] / pk))
    return R, Q


if __name__ == "__main__":
    J = json.load(open(os.environ["PANEL"] + ".json")); t0 = J["t0"]; by = {}; Q = []
    with cf.ProcessPoolExecutor(7) as ex:
        for R, q in ex.map(job, [(j, s, t0) for j, s in enumerate(J["syms"])], chunksize=6):
            Q += q
            for r in R:
                by.setdefault(r[0], []).append(r)
    a, m, z = (P.H(x) - t0 for x in ("2020-07-01", "2024-01-01", "2026-12-01")); K = {}; PER = (("20~23", a, m), ("24~26", m, z))
    for vi, nm in enumerate(V):
        for lab, u, w in PER:
            g = np.random.default_rng(5); A = [r for r in by.get(vi, []) if u <= r[3] < w]; p = np.array([r[5] for r in A]); s = np.array([r[7] for r in A]); f1 = np.array([r[8] for r in A]); mo = np.array([r[3] // 730 for r in A]); ms = [p[mo == k] for k in np.unique(mo)]
            bs = [np.concatenate([ms[i] for i in g.integers(0, len(ms), len(ms))]).mean() for _ in range(1500)]
            o = np.array([book1(sorted((A[i][:2] + (int(g.integers(1e9)),) + A[i][3:] for i in np.flatnonzero(g.random(len(A)) < .5)), key=lambda r: (r[3], r[2]))) for _ in range(300)]); lo, hi = np.percentile(bs, [5, 95]); K[vi, lab] = (p.mean(), np.median(o[:, 0]), np.median(o[:, 1]), lo)
            y = np.array([str(np.datetime64(int(r[3] + t0), "h"))[:4] for r in A])
            print(f"{nm} {lab} | 순환 {len(p)} 건당 {p.mean():+.1f} [{lo:+.1f}~{hi:+.1f}] 합 {p.sum():.0f} 이김 {np.mean(p>0):.0%} 최악 {p.min():.0f} | 1단계만: 이김 {np.mean(f1>0):.0%} 평균 {f1.mean():+.2f}% | 끝난 단계 {[round(float(np.mean(s == k)) * 100) for k in range(1, 5)]} | 1종목 {np.median(o[:,2]):.0f}번 합 {np.percentile(o[:,0],[5,50,95]).round().tolist()} 이익 {np.mean(o[:,0]>0):.0%} 낙폭 {np.median(o[:,1]):.0f} | { {str(k): round(float(p[y == k].mean()), 1) for k in np.unique(y)} }")
    for vi, nm in enumerate(V):
        k = [K[vi, l] for l, *_ in PER]; b = [K[0, l] for l, *_ in PER]; print(nm, "지금보다 낫다", all(x[0] > q[0] and x[1] > q[1] for x, q in zip(k, b)) and k[1][2] <= b[1][2], "· 수익 확인", all(x[3] > 0 for x in k))
    for lab, u, w in PER:
        q = [x for x in Q if u <= x[0] < w]; print(lab, "1번 신호", len(q), "· 신호 자리가 앞7일~뒤5일 최고가의", round(float(np.median([x[2] for x in q])), 3))
        for vi, nm in enumerate(V):
            d = [x[1][vi] for x in q if x[1][vi]]; print("   ", nm, "5일 안에 먼저 들어감", f"{len(d) / len(q):.0%}", "| 진입가 ÷ 신호가", np.round(np.percentile([x[0] for x in d], [25, 50, 75]) * 100, 1).tolist() if d else "-", "% | 몇 시간 먼저", np.median([x[1] for x in d]) if d else "-")
