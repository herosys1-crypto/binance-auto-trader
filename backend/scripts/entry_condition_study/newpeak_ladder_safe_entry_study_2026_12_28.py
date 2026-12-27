"""새 최고점 사다리: 손절 없이도 큰 손실이 나지 않는 진입 (2026-12-28 사장님 「가장 나쁜 순환 -5,848 이문제가 일어 나진않은 진입을 기획해줘」).

사전등록(결과 보기 전 커밋). 신호·비용·상장폐지·회복 익절(20~60%)은 앞 시험과 같다. 손절 없음·보유 기한 없음. 실제와 맞춘 것 두 가지: 펀딩이 증거금을 깎으면 강제청산이 빨라짐(든 돈의 97% 를 잃으면 청산) · 강제청산되면 순환 끝.
A 진입 조건(모든 단계에 적용) 8가지: 없음 · 상장 180일 넘음 · 3일 펀딩 합 ≥ −0.1%(숏이 몰려 비용을 무는 종목 제외) · BTC 가 30일 전보다 낮음 · 30일 저가의 2배 이상 이미 오름 · 24시간 거래대금 5천만 이상 · 상장+펀딩 · 상장+펀딩+BTC.
  × 단계 간격 25·50·100% = 24칸 (금액 100/300/1,200/2,400).
B 금액 나누기(조건 없음과 A 에서 고른 조건): 100/300/1200/2400 · 100/300/1200+예비 증거금 2,400 · 100/300/600/600+예비 2,400 · 100/300/600+예비 800 · 50/150/300/600 · 100/300/400.  예비 = 마지막 단계에 들어가면 증거금으로만 더함(강제청산가가 멀어짐).
고르는 법: 2020-07~2023 에서 순환 100번 이상인 칸 중 「1,000 넘게 잃은 순환 비율」이 가장 낮은 것(같으면 평균 큰 것). 확인 = 2024~2026-11.
「해결」 = 두 기간 모두 1,000 넘게 잃은 순환 0번. 「쓸 만함」 = 두 기간 모두 그 비율이 지금(손절 없음·조건 없음·25%)의 1/4 이하이고 순환당 평균 > 0. ⚠️ 2024~ 는 여러 번 본 자료."""
import concurrent.futures as cf, json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import newpeak_ladder_study_2026_12_27 as P
FEE = P.FEE; FN = ["없음", "상장180일", "펀딩", "BTC약세", "30일2배", "거래대금5천만", "상장+펀딩", "상장+펀딩+BTC"]
BASE = ((100, 300, 1200, 2400), 0)
LAY = {"100/300/1200/2400": BASE, "100/300/1200 +예비2400": ((100, 300, 1200), 2400), "100/300/600/600 +예비2400": ((100, 300, 600, 600), 2400), "100/300/600 +예비800": ((100, 300, 600), 800), "50/150/300/600": ((50, 150, 300, 600), 0), "100/300/400": ((100, 300, 400), 0)}
CFG = [(fi, gap, "100/300/1200/2400") for fi in range(8) for gap in (.25, .5, 1.)] if os.environ.get("PART", "A") == "A" else [(int(fi), gap, l) for fi in os.environ["FI"].split(",") for gap in (.25, .5, 1.) for l in LAY]


def cycle(o, h, l, c, f, B, ok4, i4, gap, N, rsv):
    n = len(c); st = 0; q = av = real = worst = 0.0; t = i4 * 4 + 4; t0 = t; last = t; ref = B["h"][i4 - 42:i4 + 1].max(); nw = -1.0; nwi = 0; go = True; nan = 0; px = c[t - 1]; U = le = T = X = 0.0; end = "보유"
    while t < n:
        if go and np.isfinite(o[t]):
            a = N[st]; av = (q * av + a) / (q + a / o[t]) if q else o[t]; q += a / o[t]; real -= a * FEE; st += 1; U += a; last = t; go = False; ref = max(ref, nw); nw = -1.0; le = o[t]
            T = av * (1 - min(.6, max(.2, -real / U + .1)))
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
    FL = [np.ones(m, bool), age, fu, btc, dbl, vol, age & fu, age & fu & btc]; sig = []
    for k in np.where(rev)[0]:
        if k < 42 or not ok[k - 42:k + 1].all():
            continue
        top = B["h"][k - 2:k + 1].max(); pk = k - 2 + int(B["h"][k - 2:k + 1].argmax())
        if top >= B["h"][k - 42:k + 1].max() and B["q"][k - 5:k + 1].sum() >= 1e7 and top / B["l"][max(0, pk - 6):pk + 1].min() - 1 >= .2:
            sig.append(k)
    R = []
    for gi, (fi, gap, lay) in enumerate(CFG):
        free = -1
        for k in sig:
            if k > free and FL[fi][k] and k * 4 + 4 < n:
                z = cycle(o, h, l, c, f, B, FL[fi], k, gap, *LAY[lay]); free = z[1] // 4; R.append((gi, j, *z))
    return R


if __name__ == "__main__":
    J = json.load(open(os.environ["PANEL"] + ".json")); t0 = J["t0"]; jb = J["syms"].index("BTCUSDT"); by = {}
    with cf.ProcessPoolExecutor(7) as ex:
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
        tab.append((gi, out)); print(f"{FN[fi]:<12} 간격{gap:.0%} {lay} | " + " | ".join(f"{y} {x[0]}번 평균 {x[1]:+.1f} 이김 {x[2]:.1%} 최악 {x[3]:.0f} · 1000넘게 잃음 {x[4]}번({x[5]:.2%}) 끝단계 {x[6]:.1%} · 1종목 합 {x[7]:+.0f} 낙폭 {x[8]:.0f}" for y, x in zip(("20~23", "24~26"), out)), flush=True)
    b = tab[0][1]; c = sorted((x for x in tab if x[1][0][0] >= 100), key=lambda x: (round(x[1][0][5], 5), -x[1][0][1])); print("고른 칸:", CFG[c[0][0]])
    for gi, out in tab:
        if all(x[4] == 0 for x in out): print("해결:", FN[CFG[gi][0]], CFG[gi][1:])
        elif all(x[5] <= y[5] / 4 and x[1] > 0 for x, y in zip(out, b)): print("쓸 만함:", FN[CFG[gi][0]], CFG[gi][1:])
