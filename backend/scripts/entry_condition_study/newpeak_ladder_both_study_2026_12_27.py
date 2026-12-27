"""새 최고점·최저점 사다리 3차: 급등 SHORT + 급락 LONG, 자주·조금씩, 마지막 단계는 버팀 (2026-12-27 사장님 「롱도 4h 기준 급락하면 같은 조건으로 찾아줘 100 300 1200 2400
자주 들어가서 조금이라도 수익을 쌓아가는 전략이고 아주 더물게 모두 청산되어도 내가 수종으로 포지션 진입이 아니라 증거금만 추가해서 수익을 만들어 볼께」).

사전등록. 신호는 1차와 같고 LONG 은 거울(7일 최저 · 24시간 고가 대비 g 급락 · 양봉이고 직전 종가보다 높음). 다음 단계 = 새 최고점(최저점)을 다시 확인했을 때만. 1배.
 익절 = 이번 순환에서 잃은 돈을 모두 메우고 든 돈의 x% 를 더 벌 때(x 3·5·10). 1~3단계 손절 = 평단 15·25% 또는 없음(합쳐서 물타기). 4단계(2,400)는 손절 없이 버팀, 120일이면 시가평가로 닫음.
 급등락 g 10·20·30%. 방향마다 27칸. 비용 0.10%·실제 펀딩·상장폐지 포함·동시 방향별 3종목.
고르기 2020-07~2023(순환 150번 이상, 합 ÷ 낙폭 최대 · 낙폭은 순환 중 평가손실 포함), 확인 2024~2026-11: ①합>0 ②이긴 순환 ≥90% ③세 해 중 2해 이상 이익 ④상위 3번 빼도 이익 ⑤낙폭 ≤ 4,000.
함께 보고: 4단계까지 간 비율 · 120일 안에 못 빠져나온 순환 · 증거금을 더 넣어야 했을 금액(1배 격리 = 평가손실이 든 돈의 97% 를 넘은 만큼, LONG 1배는 없음).
⚠️ 확인 구간은 앞의 두 시험에서 SHORT 를 이미 봤다. 주문·키 없음."""
import concurrent.futures as cf, itertools, json, os, sys
import numpy as np
D = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, D)
import newpeak_ladder_study_2026_12_27 as P
N, FEE, MAXH = (100, 300, 1200, 2400), 0.001, 2880
GRID = list(itertools.product((1, -1), (.1, .2, .3), (.03, .05, .1), (.15, .25, None)))      # 1 = SHORT, -1 = LONG


def cycle(s, o, h, l, c, F, last_ok, A4, rev, ok, i4, x, sl):
    """돌려줌: 시작, 끝, 손익, 최악 평가손익, 단계, 못 빠져나옴, 더 필요한 증거금, 마지막 4시간봉."""
    n = len(c); bad, good = (h, l) if s > 0 else (l, h); st = 0; q = av = real = worst = need = 0.0; t = i4 * 4 + 4; t0 = last = t; ref = A4[i4 - 42:i4 + 1].max(); nw = -np.inf; nwi = 0; go = True; stuck = 0; T = 0.0
    while t < n and t <= last_ok:
        if go and np.isfinite(o[t]):
            a = N[st]; av = (q * av + a) / (q + a / o[t]) if q else o[t]; q += a / o[t]; real -= a * FEE; st += 1; last = t; go = False; ref = max(ref, nw); nw = -np.inf
            m = max(0.0, -real) / (q * av) + x + FEE; T = av * (1 - s * min(m, .9))
            if st == 4:                                                     # 버팀: 익절까지 한 번에 찾는다
                e = min(n, last_ok + 1, t + MAXH); g = np.flatnonzero(good[t:e] <= T if s > 0 else good[t:e] >= T); z = t + int(g[0]) if len(g) else e - 1
                w = np.nanmax(s * (bad[t:z + 1] - av)); out = T if len(g) else c[z]; stuck = 0 if len(g) else 1
                worst = min(worst, real - q * w); need = max(0.0, q * w - .97 * q * av) if s > 0 else 0.0
                real += s * q * (F[z] - F[t - 1]) + s * q * (av - out) - q * out * FEE
                return t0, z, real, min(worst, real), 4, stuck, need, z // 4
        if np.isfinite(c[t]) and q:
            out = None; w = False
            if sl and s * (bad[t] - av * (1 + s * sl)) >= 0:
                X = av * (1 + s * sl); out = X if s * (o[t] - X) < 0 else o[t]
            elif s * (good[t] - T) <= 0:
                out = T if s * (o[t] - T) > 0 else o[t]; w = True
            elif t - last >= MAXH:
                out = c[t]; w = True; stuck = 1
            real += s * q * (F[t] - F[t - 1]); worst = min(worst, real - s * q * ((out or bad[t]) - av))
            if out:
                real += s * q * (av - out) - q * out * FEE; q = 0.0
                if w:
                    break
        if t % 4 == 3:
            k = t // 4
            if ok[k]:
                if A4[k] > max(ref, nw):
                    nw = A4[k]; nwi = k
                go = nw > -np.inf and k - nwi <= 2 and bool(rev[k])
            if not q and not go and t - max(last, nwi * 4 if nw > -np.inf else 0) >= 720:
                break
        t += 1
    t = min(t, last_ok)
    if q:
        real += s * q * (av - c[t]) - q * c[t] * FEE; stuck = 1
    return t0, t, real, min(worst, real), st, stuck, need, t // 4


def one(a):
    j, sy, t0 = a; Z = np.load(os.environ["PANEL"], mmap_mode="r"); n = len(Z) // 4 * 4; o, h, l, c, v = np.array(Z[:n, j], "f8").T; fin = np.isfinite(c)
    if sy in P.NON or fin.sum() < 200:
        return []
    f = np.zeros(n); p = os.path.join(D, "cache_funding_full", sy + ".json")
    for ms, r in (json.load(open(p)) if os.path.exists(p) else []):
        k = round(ms / 3_600_000) - t0 - 1
        if 0 <= k < n:
            f[k] += r
    F = np.append(np.cumsum(np.nan_to_num(c) * f), 0.0); lo = int(np.flatnonzero(fin)[-1]); g4 = lambda z: z.reshape(-1, 4); ok = fin.reshape(-1, 4).all(1); H4, L4, C4, O4, Q4 = g4(h).max(1), g4(l).min(1), g4(c)[:, 3], g4(o)[:, 0], np.nan_to_num(g4(v)).sum(1); R = []
    for s in (1, -1):
        A4 = np.where(ok, H4 if s > 0 else -L4, -np.inf); rev = np.zeros(len(ok), bool); rev[1:] = ok[1:] & ok[:-1] & (s * (C4[1:] - O4[1:]) < 0) & (s * (C4[1:] - C4[:-1]) < 0); sig = []
        for k in np.where(rev)[0]:
            if k < 42 or not ok[k - 42:k + 1].all() or Q4[k - 5:k + 1].sum() < 1e7:
                continue
            w = A4[k - 2:k + 1]
            if w.max() >= A4[k - 42:k + 1].max():
                pk = k - 2 + int(w.argmax()); i = max(0, pk - 6); sig.append((k, H4[pk] / L4[i:pk + 1].min() - 1 if s > 0 else 1 - L4[pk] / H4[i:pk + 1].max()))
        for gi, (gs, g, x, sl) in enumerate(GRID):
            if gs == s:
                free = -1
                for k, sz in sig:
                    if sz >= g and k > free and k * 4 + 4 < n:
                        z = cycle(s, o, h, l, c, F, lo, A4, rev, ok, k, x, sl); free = z[7]; R.append((gi, 0, j, *z[:7]))
    return R


if __name__ == "__main__":
    J = json.load(open(os.environ["PANEL"] + ".json")); t0 = J["t0"]; by = {}
    with cf.ProcessPoolExecutor(7) as ex:
        for R in ex.map(one, [(j, s, t0) for j, s in enumerate(J["syms"])], chunksize=6):
            for r in R:
                by.setdefault(r[0], []).append(r)
    a, m, z = (P.H(x) - t0 for x in ("2020-07-01", "2024-01-01", "2026-12-01")); yr = lambda q: str(np.datetime64(int(q + t0), "h"))[:4]
    for s in (1, -1):
        T = []
        for gi, G in enumerate(GRID):
            if G[0] == s:
                e, d, u = P.book(by.get(gi, []), a, m); e2, d2, u2 = P.book(by.get(gi, []), m, z); T.append((e / max(d, 1) if len(u) >= 150 else -9, gi, len(u), e, d, len(u2), e2, d2))
        print("=====", "SHORT(급등)" if s > 0 else "LONG(급락)", "27칸 이익: 고름", sum(q[3] > 0 for q in T), "확인", sum(q[6] > 0 for q in T), "둘 다", sum(q[3] > 0 and q[6] > 0 for q in T))
        for q in sorted(T, reverse=True)[:4]:
            print("  g%.0f%% x%.0f%% 손절 %s" % (GRID[q[1]][1] * 100, GRID[q[1]][2] * 100, GRID[q[1]][3]), "| 고름", q[2], round(q[3]), "낙폭", round(q[4]), "| 확인", q[5], round(q[6]), "낙폭", round(q[7]))
        for lab, i in (("g", 1), ("x", 2), ("손절", 3)):
            print("  ", lab, {str(v): tuple(round(np.mean([q[k] for q in T if GRID[q[1]][i] == v])) for k in (3, 4, 6, 7)) for v in dict.fromkeys(G[i] for G in GRID)}, "(고름 합·낙폭, 확인 합·낙폭)")
        b = max(T)[1]
        for lab, u, w in (("고름", a, m), ("확인", m, z)):
            e, d, r = P.book(by[b], u, w); p = np.array([q[5] for q in r]); Y = {}; C = {}
            for q in r:
                Y[yr(q[4])] = round(Y.get(yr(q[4]), 0) + q[5]); C.setdefault(q[7], []).append(q[5])
            nd = sorted((q[9] for q in r if q[9] > 0), reverse=True); mo = (w - u) / 730; four = [q for q in r if q[7] == 4]
            print("  ★", lab, len(p), "번(월", round(len(p) / mo, 1), ") 합", round(e), "낙폭", round(d), "이김", round(float((p > 0).mean()), 3), "보통 이익", round(float(np.median(p)), 1), "최악", round(p.min()), "상위3빼면", round(e - np.sort(p)[-3:].sum()), Y, "| 단계", {k: (len(v), round(sum(v))) for k, v in sorted(C.items())}, "| 4단계 못 빠져나옴", sum(q[8] for q in r), "| 평가손실 최대", round(min(q[6] for q in r)), "| 증거금 더 필요", len(nd), "번", [round(v) for v in nd[:5]], "| 4단계 보유일 중앙·최대", [round(float(v), 1) for v in (np.median([(q[4] - q[3]) / 24 for q in four]), max((q[4] - q[3]) / 24 for q in four))] if four else None)
            if lab == "확인":
                rs = np.random.default_rng(1).choice(p, (3000, len(p))).sum(1); print("    다시뽑기 90%", np.round(np.percentile(rs, [5, 95])).tolist(), "합격", [bool(v) for v in (e > 0, (p > 0).mean() >= .9, sum(v > 0 for y, v in Y.items() if y in ("2024", "2025", "2026")) >= 2, e - np.sort(p)[-3:].sum() > 0, d <= 4000)])
