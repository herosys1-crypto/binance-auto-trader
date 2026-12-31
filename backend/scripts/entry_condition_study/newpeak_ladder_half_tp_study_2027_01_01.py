"""새 최고점 사다리 익절을 「오른 폭의 절반을 되돌린 자리」로 바꾸기 + 단계 3·10·20배 (2027-01-01 사장님
「사다리 익절을 절반 되돌림으로 바꿔서 시험해주고 초극단은 20배 상승 극단은 10배 일반 3배로 해야 해」).

사전등록(결과 보기 전 커밋 · 배수 3·10·20 은 사장님, 나머지 숫자는 Claude가 정함). 신호·비용·펀딩·강제청산·상장폐지는 newpeak_ladder_safe_entry_study_2026_12_28 그대로.
 지금 실매매와 같은 바탕: 금액 100/300/1,200/2,400 · 간격 50% · 손절 없음 · OBV 25% 이상 되돌린 뒤에만(모든 단계).
 배수 = 그때까지의 최고가 ÷ 최고가 앞 30일 최저가. 첫 진입 때의 배수로 거른다: 전부 · 3배 이상 · 10배 이상 · 20배 이상.
 익절 세 가지: 지금(평단 대비 20~60%, 손실 회복 + 10%) · 절반(최고가와 30일 저가의 가운데, 단 순이익 2% 이상일 때만) · 절반10(가운데, 단 순이익 10% 이상). 새 최고가가 나오면 가운데도 올라간다.
 「지금보다 낫다」 = 2020-07~2023 과 2024~2026-11 둘 다 순환 평균이 높고 1,000 넘게 잃은 비율이 높지 않고 1종목 낙폭이 크지 않음. ⚠️ 2024~ 는 여러 번 본 자료."""
import concurrent.futures as cf, json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import newpeak_ladder_study_2026_12_27 as P
from obv_hold_use_study_2026_12_31 import drop4
FEE = P.FEE; FN = ["전부", "3배이상", "10배이상", "20배이상"]; MT = [0, 3, 10, 20]; TP = ["지금", "절반", "절반10"]
LAY = {"L": ((100, 300, 1200, 2400), 0)}; CFG = [(fi, tp, "L") for fi in range(4) for tp in TP]


def cycle(o, h, l, c, f, B, ok4, i4, tp, N, rsv):
    gap = .5; lo30 = None
    n = len(c); st = 0; q = av = real = worst = 0.0; t = i4 * 4 + 4; t0 = t; last = t; ref = B["h"][i4 - 42:i4 + 1].max(); nw = -1.0; nwi = 0; go = True; nan = 0; px = c[t - 1]; U = le = T = X = 0.0; end = "보유"
    while t < n:
        if go and np.isfinite(o[t]):
            a = N[st]; av = (q * av + a) / (q + a / o[t]) if q else o[t]; q += a / o[t]; real -= a * FEE; st += 1; U += a; last = t; go = False; ref = max(ref, nw); nw = -1.0; le = o[t]
            if tp == "지금": T = av * (1 - min(.6, max(.2, -real / U + .1)))
            else:
                k = (t - 1) // 4; p = max(0, k - 2) + int(np.argmax(B["h"][max(0, k - 2):k + 1])); lo = B["l"][max(0, p - 180):p + 1].min(); lo30 = lo if lo30 is None else min(lo30, lo); FLR = .02 if tp == "절반" else .10; T = min((ref + lo30) / 2, av * (1 - (-real / U + FLR + FEE)))
        if np.isfinite(c[t]):
            nan = 0; px = c[t]; X = av + (.97 * (U + (rsv if st == len(N) else 0)) + real) / q
            if h[t] >= X:
                real += q * (av - X); worst = min(worst, real); q = 0.0; end = "강제청산"; break
            if l[t] <= T:
                out = min(T, o[t]); real += q * (av - out) - q * out * FEE; q = 0.0; end = "익절"; break
            real += q * c[t] * f[t]; worst = min(worst, real + q * (av - h[t]))
        else:
            nan += 1
            if nan >= 72:
                break
        if tp != "지금" and t % 4 == 3 and B["ok"][t // 4] and q: T = min((max(ref, nw, B["h"][t // 4]) + lo30) / 2, av * (1 - (-real / U + FLR + FEE)))
        if t % 4 == 3 and st < len(N):
            k = t // 4
            if B["ok"][k]:
                if B["h"][k] > max(ref, nw):
                    nw = B["h"][k]; nwi = k
                go = nw > 0 and k - nwi <= 2 and bool(B["rev"][k]) and c[t] >= le * (1 + gap) and bool(ok4[k])
        t += 1
    if q:
        real += q * (av - px) - q * px * FEE
    e = min(t, n - 1)
    return t0, e, real, min(worst, real), st, end


def job(a):
    j, s, t0, jb = a; A = np.load(os.environ["PANEL"], mmap_mode="r"); n = len(A) // 4 * 4; o, h, l, c, v = np.array(A[:n, j], "f8").T; fin = np.isfinite(c)
    if s in P.NON or fin.sum() < 200:
        return []
    f = np.zeros(n); p = os.path.join(P.D, "cache_funding_full", s + ".json")
    for ms, r in (json.load(open(p)) if os.path.exists(p) else []):
        k = round(ms / 3_600_000) - t0 - 1
        if 0 <= k < n:
            f[k] += r
    m = n // 4; g4 = lambda z: z.reshape(-1, 4); ok = fin.reshape(-1, 4).all(1)
    B = {"ok": ok, "h": np.where(ok, g4(h).max(1), -1), "l": np.where(ok, g4(l).min(1), 1e18), "c": g4(c)[:, 3], "o": g4(o)[:, 0], "q": np.nan_to_num(g4(v)).sum(1)}
    rev = np.zeros(m, bool); rev[1:] = ok[1:] & ok[:-1] & (B["c"][1:] < B["o"][1:]) & (B["c"][1:] < B["c"][:-1]); B["rev"] = rev; K = np.arange(m)
    age = K - np.argmax(ok) >= 180 * 6; cf_ = np.concatenate([[0], np.cumsum(f)]); fu = cf_[(K + 1) * 4] - cf_[np.maximum((K + 1) * 4 - 72, 0)] >= -.001
    bc = np.array(A[:n, jb, 3], "f8")[3::4]; btc = np.zeros(m, bool); btc[180:] = bc[180:] < bc[:-180]
    low = np.array([B["l"][max(0, k - 179):k + 1].min() for k in K]); dbl = B["c"] >= 2 * low; cq = np.concatenate([[0], np.cumsum(B["q"])]); vol = cq[K + 1] - cq[np.maximum(K - 5, 0)] >= 5e7
    vv = B["q"] / np.maximum(B["c"], 1e-12); ob = np.array([k > 43 and bool(rev[k]) and drop4(B["h"], B["l"], B["c"], vv, k) >= .25 for k in K])
    def mult(k): p = max(0, k - 2) + int(np.argmax(B["h"][max(0, k - 2):k + 1])); return B["h"][p] / B["l"][max(0, p - 180):p + 1].min()
    sig = []
    for k in np.where(rev)[0]:
        if k < 42 or not ok[k - 42:k + 1].all():
            continue
        top = B["h"][k - 2:k + 1].max(); pk = k - 2 + int(B["h"][k - 2:k + 1].argmax())
        if top >= B["h"][k - 42:k + 1].max() and B["q"][k - 5:k + 1].sum() >= 1e7 and top / B["l"][max(0, pk - 6):pk + 1].min() - 1 >= .2:
            sig.append(k)
    R = []
    for gi, (fi, gap, lay) in enumerate(CFG):
        free = -1; sg = [(k, mult(k)) for k in sig if ob[k]]
        for k, g in sg:
            if k > free and g >= MT[fi] and k * 4 + 4 < n:
                z = cycle(o, h, l, c, f, B, ob, k, gap, *LAY[lay]); free = z[1] // 4; R.append((gi, j, *z, g))
    return R


if __name__ == "__main__":
    J = json.load(open(os.environ["PANEL"] + ".json")); t0 = J["t0"]; jb = J["syms"].index("BTCUSDT"); by = {}
    with cf.ProcessPoolExecutor(6) as ex:
        for R in ex.map(job, [(j, s, t0, jb) for j, s in enumerate(J["syms"])], chunksize=6):
            for r in R:
                by.setdefault(r[0], []).append(r[1:])
    a, m, z = (P.H(x) - t0 for x in ("2020-07-01", "2024-01-01", "2026-12-01")); tab = []
    for gi, (fi, gap, lay) in enumerate(CFG):
        out = []
        for u, w in ((a, m), (m, z)):
            A = [r for r in by.get(gi, []) if u <= r[1] < w]; p = np.array([r[3] for r in A]) if A else np.zeros(1); g = np.random.default_rng(5); s1 = []
            for _ in range(100):
                end = -1; e = pk = dd = 0.0
                for i in sorted(np.flatnonzero(g.random(len(A)) < .5), key=lambda i: A[i][1]):
                    r = A[i]
                    if r[1] >= end:
                        end = r[2]; dd = max(dd, pk - (e + r[4])); e += r[3]; pk = max(pk, e); dd = max(dd, pk - e)
                s1.append((e, dd))
            out.append((len(A), p.mean(), np.mean(p > 0), p.min(), int((p < -1000).sum()), np.mean(p < -1000), np.mean([r[5] == len(LAY[lay][0]) for r in A]) if A else 0, *np.median(s1, 0)))
        tab.append((gi, out)); print(f"{FN[fi]:<12} 익절 {gap} | " + " | ".join(f"{y} {x[0]}번 평균 {x[1]:+.1f} 이김 {x[2]:.1%} 최악 {x[3]:.0f} · 1000넘게 잃음 {x[4]}번({x[5]:.2%}) 끝단계 {x[6]:.1%} · 1종목 합 {x[7]:+.0f} 낙폭 {x[8]:.0f}" for y, x in zip(("20~23", "24~26"), out)), flush=True)
    T = dict(tab)
    for gi, (fi, tp, _) in enumerate(CFG):
        if tp == "지금": base = T[gi]; continue
        print(FN[fi], tp, "→", "지금보다 나음" if all(x[1] > y[1] and x[5] <= y[5] and x[8] <= y[8] for x, y in zip(T[gi], base)) else "낫지 않음")
    print("== 전부 칸을 첫 진입 배수로 나눔(24~26)")
    for gi in range(3):
        for u, w in ((0, 3), (3, 10), (10, 20), (20, 1e9)):
            A = [r for r in by.get(gi, []) if m <= r[1] < z and u <= r[7] < w]; d = [(r[2] - r[1]) / 24 for r in A]
            if A: q = np.array([r[3] for r in A]); print(f"   {CFG[gi][1]:5s} {u}~{w:.0f}배 {len(A):4d}번 평균 {q.mean():+.1f} 이김 {(q > 0).mean():.0%} 최악 {q.min():.0f} 1000넘게 {(q < -1000).sum()} 강제청산 {np.mean([r[6] == '강제청산' for r in A]):.1%} 보유 중앙 {np.median(d):.1f}일 상위10% {np.quantile(d, .9):.0f}일")
