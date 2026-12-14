"""최종 조합: 비트코인 일봉 OBV·MACD(시장) × 코인 OBV·MACD. 이웃(평균 길이·하루 늦게)·동시 보유·밀림·달/국면 다시뽑기·BTW/POWER."""
from obv_macd_market_2026_12_15 import *
def reg(U, n=20, lag=0, m=(12, 26, 9)):
    t, v = U["BTCUSDT"]; T, Q = agg(t, v, 24); c = Q[:, 3]; ob = np.cumsum(np.sign(np.diff(c, prepend=c[0])) * Q[:, 4]); mac = ema(c, m[0]) - ema(c, m[1]); h = mac - ema(mac, m[2]); a = sma(ob, n); f = np.where((ob > a) & (h > 0), 1, np.where((ob < a) & (h < 0), -1, 0))
    return {int(x) // DAY + 1 + lag: int(y) for x, y in zip(T[40:], f[40:])}
def fl(w, g, s): return [x for x in w if g.get(x[0] // DAY, 0) in s]
def dedup(w):
    o, last = [], {}
    for x in sorted(w):
        if x[0] > last.get(x[2], 0): o.append(x); last[x[2]] = x[1]
    return o
def out(U, tag, w, k): 
    rep(U, k[:1] + (tag, "") + k[3:], w)
if __name__ == "__main__":
    U = universe(); g = reg(U); X, _ = pickle.load(open(os.environ["TEMP"] + "/mktX.pkl", "rb")); yr = lambda d: D.fromtimestamp(d * 86400, Z.utc).year
    print("## 시장 스위치 이웃 (아무 알트 · 하루 한 번)")
    for n in (10, 15, 20, 30, 50):
        for lag in (0, 1, 3):
            q = reg(U, n, lag); r = []
            for s, i in ((1, 1), (-1, 3)): S = [d for d in X if q.get(d, 0) == s]; k, a, b = episodes(sorted(S), X, i); r.append(f"{'강세 LONG15/60' if s > 0 else '약세 SHORT30/30'} {np.mean([X[d][i] for d in S]):+.2f} ({fm([np.mean([X[d][i] for d in S if yr(d) == y]) for y in (2023, 2024, 2025, 2026)])}) [{a:+.1f},{b:+.1f}]")
            print(f"OBV평균 {n}일·{lag}일 늦게: " + " | ".join(r), flush=True)
    W_ = {}
    with Pool(10) as p:
        for s, o in p.imap_unordered(weak, [(s, t, v) for s, (t, v) in U.items()], 8):
            for k, w in o: W_.setdefault(k, []).append(w)
    XT2["S"]["손30/익30"] = (.30, .30, 30); K = ("S", "", "", "손30/익30"); print("\n## 코인 약한 바닥 × 비트코인")
    for k in ("바탕(급등·조정·저점 10%안)", "+OBV<평균·MACD히스토<0", "+OBV 신저점·히스토<0", "+OBV<평균·히스토<0·저점 3~7일", "저점 3~7일만"):
        for s, n in (((-1,), "BTC 약세"), ((0,), "엇갈림"), ((1,), "BTC 강세"), ((-1, 0), "강세만 뺌")): out(U, f"{k} × {n}", sorted(fl(W_[k], g, s)), K)
    for k in ("+OBV<평균·MACD히스토<0", "+OBV<평균·히스토<0·저점 3~7일"):
        for s, n in (((-1,), "BTC 약세"), ((-1, 0), "강세만 뺌")):
            v = sorted(fl(W_[k], g, s)); b = boot(v); p = np.array([x[3] for x in v]); L = m = 0
            for y in p: L = L + 1 if y <= 0 else 0; m = max(m, L)
            print(f"\n### {k} × {n}: 달 다시뽑기 [{b[0]:+.1f},{b[1]:+.1f}] +달 {b[3]}/{b[4]} · 상위2%뺌 {np.sort(p)[:-len(p)//50].mean():+.2f} · 밀림1% {p.mean()-2:+.2f} · 연속손실 {m}")
            for c in (3, 5, 10): z = cap(v, c); e = np.cumsum([y[3] * 10 for y in z]); print(f"  동시 {c}: {len(z)}건 합 {e[-1]:+,.0f} 낙폭 {(np.maximum.accumulate(e)-e).max():,.0f} ({fm(ys([(y[0], y[3]) for y in z]))})")
    R = pickle.load(open(os.environ["TEMP"] + "/stageR.pkl", "rb")); print("\n## LONG 동시 5개(BTC 강세)")
    for n in RU["L"]:
        for xn in ("손15/익30", "손15/익60"):
            v = R.get(("L", n, "BTC 강세", xn), [])
            if len(v) > 100: z = cap(v, 5); e = np.cumsum([y[3] * 10 for y in z]); print(f"  {n[:28]} {xn} {len(v)}건 {np.mean([y[3] for y in v]):+.2f} | 동시5 {len(z)}건 {e[-1]:+,.0f} ({fm(ys([(y[0], y[3]) for y in z]))})")
    import urllib.request as UR; k = json.load(UR.urlopen("https://fapi.binance.com/fapi/v1/klines?symbol=BTCUSDT&interval=1h&limit=1500", timeout=20)); k = k[:-1]; V = {"BTCUSDT": (np.array([int(x[0]) for x in k]), np.array([[float(y) for y in x[1:6]] for x in k]))}
    q = reg(V); print("\n지금 비트코인 국면(1 강세·0 엇갈림·-1 약세):", {D.fromtimestamp(d * 86400, Z.utc).strftime("%m-%d"): q[d] for d in sorted(q)[-16:]})
