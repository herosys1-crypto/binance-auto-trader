"""(다음 진입은 앞 진입가보다 불리한 쪽일 때만 = 2차 규칙) 2차에서 고른 규칙(급등락 20% · 단계마다 평단 25% 손절, 4단계도 · 회복 익절 최소 20% 최대 60%)을 값 조정 없이 LONG 에 그대로. SHORT 는 2차 값(+9,745 / +8,311)이 다시 나오는지 확인용."""
import concurrent.futures as cf, json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import newpeak_ladder_study_2026_12_27 as P, newpeak_ladder_both_study_2026_12_27 as W
W.GRID = [(1, .2, .1, .25), (-1, .2, .1, .25)]


def cycle(s, o, h, l, c, F, lo, A4, rev, ok, i4, x, sl):
    n = len(c); bad, good = (h, l) if s > 0 else (l, h); st = 0; q = av = real = worst = 0.0; t = i4 * 4 + 4; t0 = last = t; ref = A4[i4 - 42:i4 + 1].max(); nw = -np.inf; nwi = 0; go = True; T = 0.0; le = o[t] if t < n else 0.0
    while t < n and t <= lo:
        if go and np.isfinite(o[t]):
            a = W.N[st]; av = (q * av + a) / (q + a / o[t]) if q else o[t]; q += a / o[t]; real -= a * W.FEE; st += 1; last = t; go = False; ref = max(ref, nw); nw = -np.inf; le = o[t]
            T = av * (1 - s * min(.6, max(.2, -real / (q * av) + x)))
        if np.isfinite(c[t]) and q:
            X = av * (1 + s * sl); out = None; w = False
            if s * (bad[t] - X) >= 0:
                out = X if s * (o[t] - X) < 0 else o[t]
            elif s * (good[t] - T) <= 0:
                out = T if s * (o[t] - T) > 0 else o[t]; w = True
            elif t - last >= 1440:
                out = c[t]; w = s * (av - out) > 0
            real += s * q * (F[t] - F[t - 1]); worst = min(worst, real - s * q * ((out or bad[t]) - av))
            if out:
                real += s * q * (av - out) - q * out * W.FEE; q = 0.0
                if w or st == 4:
                    break
        if t % 4 == 3 and st < 4:
            k = t // 4
            if ok[k]:
                if A4[k] > max(ref, nw):
                    nw = A4[k]; nwi = k
                go = nw > -np.inf and k - nwi <= 2 and bool(rev[k]) and s * (c[t] - le) >= 0
            if not q and not go and t - max(last, nwi * 4 if nw > -np.inf else 0) >= 720:
                break
        t += 1
    t = min(t, lo)
    if q:
        real += s * q * (av - c[t]) - q * c[t] * W.FEE
    return t0, t, real, min(worst, real), st, 0, 0.0, t // 4


W.cycle = cycle


def job(a):
    return W.one(a)


if __name__ == "__main__":
    J = json.load(open(os.environ["PANEL"] + ".json")); t0 = J["t0"]; by = {}
    with cf.ProcessPoolExecutor(6) as ex:
        for R in ex.map(job, [(j, s, t0) for j, s in enumerate(J["syms"])], chunksize=6):
            for r in R:
                by.setdefault(r[0], []).append(r)
    a, m, z = (P.H(x) - t0 for x in ("2020-07-01", "2024-01-01", "2026-12-01"))
    for gi, nm in ((0, "SHORT"), (1, "LONG")):
        for lab, u, w in (("고름", a, m), ("확인", m, z)):
            e, d, r = P.book(by[gi], u, w); p = np.array([q[5] for q in r]); Y = {}; C = {}
            for q in r:
                y = str(np.datetime64(int(q[4] + t0), "h"))[:4]; Y[y] = round(Y.get(y, 0) + q[5]); C.setdefault(q[7], []).append(q[5])
            print(nm, lab, len(p), "번 합", round(e), "낙폭", round(d), "이김", round(float((p > 0).mean()), 2), "최악", round(p.min()), Y, {k: (len(v), round(sum(v))) for k, v in sorted(C.items())}, "다시뽑기90%", np.round(np.percentile(np.random.default_rng(1).choice(p, (3000, len(p))).sum(1), [5, 95])).tolist())
