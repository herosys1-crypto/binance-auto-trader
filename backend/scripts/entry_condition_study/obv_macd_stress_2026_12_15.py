"""반박 반영: 코인 OBV·MACD 조건 뺀 단순 규칙 · 2025-10 제외 · 비트코인 국면 단위 다시뽑기 · 밀림 1~3%."""
from obv_macd_neighbors_2026_12_15 import *
if __name__ == "__main__":
    U = universe(); g = reg(U); S = {"지표 조건 있음": (X_(), .3, .3, g), "단순(코인 지표 뺌)": (X_(c="(c == c)"), .3, .3, g)}; R = {}; days = sorted(g); ep, n = {}, 0
    for d in days:
        if g[d] == -1: n += g.get(d - 1, 0) != -1; ep[d] = n
    with Pool(10) as p:
        for o in p.imap_unordered(sig, [(s, t, v, S) for s, (t, v) in U.items()], 8):
            for k, w in o: R.setdefault(k, []).append(w)
    for k in S:
        for tag, f in (("전체", lambda x: True), ("2025-10 뺌", lambda x: D.fromtimestamp(x[0] / 1000, Z.utc).strftime("%y-%m") != "25-10")):
            w = sorted(x for x in R[k] if f(x)); p = np.array([x[3] for x in w]); c = ctl(U, w, "S", "손30/익30"); a, b = ys([(x[0], x[3]) for x in w]), ys(c); E, C = {}, {}
            for x in w: E.setdefault(ep[x[0] // DAY], []).append(x[3])
            for T, q in c: C.setdefault(ep[T // DAY], []).append(q)
            K = list(E); rr = random.Random(1); bs, be = [], []
            for _ in range(2000): z = [rr.choice(K) for _ in K]; m = np.mean(sum((E[i] for i in z), [])); bs.append(m); be.append(m - np.mean(sum((C.get(i, []) for i in z), [])))
            bs.sort(); be.sort(); z = cap(w, 5); e = np.cumsum([y[3] * 10 for y in z])
            print(f"{k}·{tag}: {len(w)}건 승{100*(p>0).mean():.0f}% 건당{p.mean():+.2f} ({fm(a)}) 무작위와 차 {p.mean()-np.mean([q for _, q in c]):+.2f} ({fm([x-y for x, y in zip(a, b)])}) | 국면 {len(K)}개 중 + {sum(np.mean(q) > 0 for q in E.values())} · 건당90%[{bs[100]:+.1f},{bs[1899]:+.1f}] 차90%[{be[100]:+.1f},{be[1899]:+.1f}] | 밀림 1%/2%/3% {p.mean()-2:+.1f}/{p.mean()-4:+.1f}/{p.mean()-6:+.1f} | 동시5 {len(z)}건 {e[-1]:+,.0f} 낙폭 {(np.maximum.accumulate(e)-e).max():,.0f}", flush=True)
