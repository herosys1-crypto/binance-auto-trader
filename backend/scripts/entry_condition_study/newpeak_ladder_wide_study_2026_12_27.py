"""새 최고점 사다리 2차: 첫 진입 뒤 +500% 까지 견디기 (2026-12-27 사장님 「첫진입후 500% 까지 상승해도 수익을 낼수 있는 로직이면 될것같아 2400이 청산되어도 되는」).
1차(dc6aa33)는 불합격 — 확인 구간 손실이 4단계까지 간 순환에서 나왔다. 사전등록: 신호·금액·비용·합격 기준 5개·고르는 법은 1차와 같고 아래만 다르다.
 다음 단계 = 새 최고점 확인 + 앞 진입가보다 간격 s 이상 위 (0·30·50·80%. 80% 면 네 단계가 1→5.8배를 덮음)
 손절 25·50·97%(97 = 손절 없이 1배 격리 강제청산, 그 단계 돈 전부 잃음)
 익절 20·30% 또는 「회복」(이번 순환에서 잃은 돈 + 든 돈의 10% 를 벌 때까지, 최소 20%·최대 60% 하락)
 급등 20·50%. 익절하면 순환 끝. 보유 60일 상한, 빈 채로 30일 다음 단계가 없으면 끝. = 72칸.
⚠️ 확인 구간 2024~2026 은 1차에서 한 번 봤다 → 통과해도 새 증거로는 약하다(그림자까지만).
따로: 첫 진입가 대비 2·3·4·6배 넘게 오른 순환의 수와 손익."""
import concurrent.futures as cf, itertools, json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import newpeak_ladder_study_2026_12_27 as P
P.GRID = list(itertools.product((.2, .5), (.2, .3, "회복"), (.25, .5, .97), (0, .3, .5, .8))); FEE = P.FEE


def cycle(o, h, l, c, f, B, i4, tp, sl, gap, N):
    n = len(c); st = 0; q = av = real = worst = 0.0; t = i4 * 4 + 4; t0 = t; last = t; ref = B["h"][i4 - 42:i4 + 1].max(); nw = -1.0; nwi = 0; px = c[t - 1]; go = True; nan = 0; e0 = le = None; top = 1.0; T = 0
    while t < n:
        if go and np.isfinite(o[t]):
            a = N[st]; av = (q * av + a) / (q + a / o[t]) if q else o[t]; q += a / o[t]; real -= a * FEE; st += 1; last = t; go = False; ref = max(ref, nw); nw = -1.0; le = o[t]; e0 = e0 or le
            T = av * (1 - (min(.6, max(.2, -real / (q * av) + .1)) if tp == "회복" else tp))
        if np.isfinite(c[t]):
            nan = 0; px = c[t]; top = max(top, h[t] / e0) if e0 else top
            if q:
                out = None; X = av * (1 + sl); w = False
                if h[t] >= X:
                    out = max(X, o[t]) if sl < .9 else X
                elif l[t] <= T:
                    out = min(T, o[t]); w = True
                elif t - last >= 1440:
                    out = c[t]; w = out < av
                real += q * c[t] * f[t]; worst = min(worst, real + q * (av - (out if out else h[t])))
                if out:
                    real += q * (av - out) - q * out * FEE; q = 0.0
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
                go = nw > 0 and k - nwi <= 2 and bool(B["rev"][k]) and c[t] >= le * (1 + gap)
            if not q and not go and t - max(last, nwi * 4 if nw > 0 else 0) >= 720:
                break
        t += 1
    if q:
        real += q * (av - px) - q * px * FEE
    return t0, min(t, n - 1), real, min(worst, real), st, top, min(t, n - 1) // 4


P.cycle = cycle


def job(a):
    return P.one(a)


if __name__ == "__main__":
    J = json.load(open(os.environ["PANEL"] + ".json")); t0 = J["t0"]; by = {}; G = P.GRID
    with cf.ProcessPoolExecutor(7) as ex:
        for R in ex.map(job, [(j, s, t0) for j, s in enumerate(J["syms"])], chunksize=6):
            for r in R:
                by.setdefault((r[0], r[1]), []).append(r)
    a, m, z = (P.H(x) - t0 for x in ("2020-07-01", "2024-01-01", "2026-12-01")); T = []
    for gi in range(len(G)):
        e, d, o = P.book(by.get((gi, "L"), []), a, m); e2, d2, o2 = P.book(by.get((gi, "L"), []), m, z); T.append((e / max(d, 1) if len(o) >= 60 else -9, gi, len(o), e, d, len(o2), e2, d2))
    show = lambda x: print("  급등%.0f%% 익절 %s 손절%.0f%% 간격%.0f%%" % (G[x[1]][0] * 100, G[x[1]][1], G[x[1]][2] * 100, G[x[1]][3] * 100), "| 고름", x[2], "번 합", round(x[3]), "낙폭", round(x[4]), "| 확인", x[5], "번 합", round(x[6]), "낙폭", round(x[7]))
    print("72칸 중 이익: 고름", sum(x[3] > 0 for x in T), "· 확인", sum(x[6] > 0 for x in T), "· 둘 다", sum(x[3] > 0 and x[6] > 0 for x in T)); [show(x) for x in sorted(T, reverse=True)[:6]]
    for lab, i in (("간격", 3), ("손절", 2), ("익절", 1), ("급등", 0)):
        print(lab, {str(v): tuple(round(np.mean([x[k] for x in T if G[x[1]][i] == v])) for k in (3, 4, 6, 7)) for v in dict.fromkeys(g[i] for g in G)}, "(평균 고름 합·낙폭, 확인 합·낙폭)")
    b = max(T)[1]; yr = lambda h: str(np.datetime64(int(h + t0), "h"))[:4]; K = {}
    for nm, tag in (("L", "사다리"), ("F", "1000씩 똑같이")):
        for lab, u, w in (("고름", a, m), ("확인", m, z)):
            e, d, o = P.book(by[(b, nm)], u, w); p = np.array([r[5] for r in o]); Y = {}; C = {}
            for r in o:
                Y[yr(r[4])] = round(Y.get(yr(r[4]), 0) + r[5]); C.setdefault(r[7], []).append(r[5])
            K[nm, lab] = (e, d, Y, e - np.sort(p)[-3:].sum()); print(tag, lab, len(o), "번 합", round(e), "낙폭", round(d), "합/낙폭", round(e / d, 2), "이김", round(float((p > 0).mean()), 2), "최악", round(p.min()), "상위3 빼면", round(K[nm, lab][3]), Y, "| 단계", {k: (len(v), round(sum(v))) for k, v in sorted(C.items())})
            if nm == "L":
                q = np.random.default_rng(1).choice(p, (4000, len(p))).sum(1); print("   다시뽑기 90%", np.round(np.percentile(q, [5, 95])).tolist(), "| 첫 진입 뒤 최고 배수별 (번, 이긴 번, 합)", {f"{x}~{y}배": (len(v), sum(i > 0 for i in v), round(sum(v))) for x, y in ((1, 1.5), (1.5, 2), (2, 3), (3, 4), (4, 6), (6, 999)) for v in [[r[5] for r in o if x <= r[8] < y]]})
    k = K["L", "확인"]; e, d = K["F", "확인"][:2]; print("합격", [bool(v) for v in (k[0] > 0, k[1] <= 4000, sum(v > 0 for y, v in k[2].items() if y in ("2024", "2025", "2026")) >= 2, k[3] > 0, k[0] / k[1] > e / d)])
    print("80% 간격 칸들 — 4배 넘게 오른 순환"); 
    for gi, g in enumerate(G):
        if g[3] == .8 and g[0] == .2:
            o = P.book(by[(gi, "L")], a, z)[2]; v = [r for r in o if r[8] >= 4]; w = [r for r in o if r[8] >= 6]; print("  ", g[1:3], "전체", len(o), round(sum(r[5] for r in o)), "| 4배↑", len(v), "번 이김", sum(r[5] > 0 for r in v), "합", round(sum(r[5] for r in v)), "| 6배↑", len(w), "번 이김", sum(r[5] > 0 for r in w), "합", round(sum(r[5] for r in w)), "| 최악", round(min(r[5] for r in o)))
