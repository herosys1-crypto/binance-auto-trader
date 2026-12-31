"""사다리: 강제청산돼도 다음 새 최고점에서 이어 가기 (2027-01-01 사장님 「진입신호는 1.08 부터잖아」 — MAGMA 첫 신호 1.0677 부터 100→300→1,200→2,400.
처음 말씀 「첫번째와 두번째가 모두 청산이 되어도 최고점이 아니면 다음단계는 진입하지 않아 … 1200까지 진입해도 청산되면 다음은 최고점에 2400 이 마지막」).

사전등록(결과 보기 전 커밋 · Claude가 정함). 바탕은 newpeak_ladder_half_tp_study 와 같음(간격 50%, 지금 익절 20~60%, 비용·펀딩). 1배라 단계마다 든 돈의 97% 를 잃으면 청산.
 끝냄 = 청산되면 순환 끝(지금 시험해 온 방식) / 이어감 = 청산 뒤 30일 안 새 최고점이 꺾이고 앞 진입가보다 50% 이상 위면 다음 금액으로 다시 진입, 4단계가 청산되면 끝.
 첫 진입 배수(최고가 ÷ 앞 30일 최저가): 전부 · 3배 이상 · 5배 이상(MAGMA 1.08 자리 = 7.5배) · 10배 이상. OBV 25% 거르기 있음/없음.
 「쓸 만함」 = 2020-07~2023 과 2024~2026-11 둘 다 순환 100번 이상 · 평균 > 0 · 24~26 주 묶음 90% 하한 > 0 · 가장 많이 번 5종목 빼도 > 0 · 1종목씩 돌린 낙폭 4,000 이하."""
import concurrent.futures as cf, json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import newpeak_ladder_study_2026_12_27 as P
from obv_hold_use_study_2026_12_31 import drop4
FEE = P.FEE; FN = ["전부", "3배이상", "5배이상", "10배이상"]; MT = [0, 3, 5, 10]
LAY = {"L": ((100, 300, 1200, 2400), 0)}; CFG = [(fi, (md, ob), "L") for ob in ("OBV25", "거르기없음") for fi in range(4) for md in ("끝냄", "이어감")]; LOG = []


def cycle(o, h, l, c, f, B, ok4, i4, md, N, rsv):
    n = len(c); st = 0; q = av = real = pr = U = worst = 0.0; t = i4 * 4 + 4; t0 = t; ref = B["h"][i4 - 42:i4 + 1].max(); nw = -1.0; nwi = 0; go = True; nan = 0; px = c[t - 1]; le = T = 0.0; end = "보유"; liq = 0; last = t
    while t < n:
        if go and np.isfinite(o[t]):
            a = N[st]; av = (q * av + a) / (q + a / o[t]) if q else o[t]; q += a / o[t]; pr -= a * FEE; st += 1; U += a; go = False; ref = max(ref, nw); nw = -1.0; le = o[t]; last = t
            T = av * (1 - min(.6, max(.2, -(real + pr) / U + .1))); LOG.append((t, st, a, o[t], T))
        if np.isfinite(c[t]):
            nan = 0; px = c[t]
            if q:
                if h[t] >= av + (.97 * U + pr) / q:
                    real -= .97 * U; q = pr = U = 0.0; liq += 1; worst = min(worst, real); last = t; LOG.append((t, "청산", real, 0, 0))
                    if md == "끝냄" or st == len(N): end = "강제청산"; break
                elif l[t] <= T:
                    out = min(T, o[t]); real += pr + q * (av - out) - q * out * FEE; q = pr = 0.0; end = "익절"; break
                else: pr += q * c[t] * f[t]; worst = min(worst, real + pr + q * (av - h[t]))
            elif t - last >= 720: end = "강제청산"; break
        else:
            nan += 1
            if nan >= 72: break
        if t % 4 == 3 and st < len(N):
            k = t // 4
            if B["ok"][k]:
                if B["h"][k] > max(ref, nw): nw = B["h"][k]; nwi = k
                go = nw > 0 and k - nwi <= 2 and bool(B["rev"][k]) and c[t] >= le * 1.5 and bool(ok4[k])
        t += 1
    if q: real += pr + q * (av - px) - q * px * FEE
    return t0, min(t, n - 1), real, min(worst, real), st, end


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
        free = -1; md, on = gap; okk = ob if on == "OBV25" else np.ones(m, bool); sg = [(k, mult(k)) for k in sig if okk[k]]
        for k, g in sg:
            if k > free and g >= MT[fi] and k * 4 + 4 < n:
                z = cycle(o, h, l, c, f, B, okk, k, md, *LAY[lay]); free = z[1] // 4; R.append((gi, j, *z, g))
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
    rng = np.random.default_rng(2)
    for gi, (fi, gp, _) in enumerate(CFG):
        A = [r for r in by.get(gi, []) if m <= r[1] < z]; Z = dict(tab)[gi]
        if len(A) < 20: continue
        p = np.array([r[3] for r in A]); u, w = np.unique([r[1] // 168 for r in A], return_inverse=True); a1, b1 = np.bincount(w, p), np.bincount(w); ix = rng.integers(0, len(u), (3000, len(u))); lo = np.quantile(a1[ix].sum(1) / b1[ix].sum(1), .1); u, w = np.unique([r[0] for r in A], return_inverse=True); keep = ~np.isin(w, np.argsort(np.bincount(w, p))[-5:]); d5 = p[keep].mean()
        good = all(x[0] >= 100 and x[1] > 0 and x[8] <= 4000 for x in Z) and lo > 0 and d5 > 0
        print(f"{FN[fi]:6s} {gp[0]} {gp[1]} 24~26 하한 {lo:+.1f} 5종목빼면 {d5:+.1f} 단계 도달 2:{np.mean([r[5] >= 2 for r in A]):.1%} 3:{np.mean([r[5] >= 3 for r in A]):.1%} 4:{np.mean([r[5] >= 4 for r in A]):.1%} →", "쓸 만함" if good else "탈락")
