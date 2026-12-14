"""flow_swing_study 2차 — 1차 사건에 큰 흐름 조건을 더하면 나아지나 + BTW 한 종목에서 실제로 어디서 들어갔나. 연구 전용."""
import pickle, urllib.request as UR
from flow_swing_study_2026_12_15 import *
def ctx(S):
    d = S[2][0]; n = len(d["t"]); wk = np.array([np.mean(d["c"][max(0, i - 42):i + 1:7]) for i in range(n)]); hi90 = roll(d["h"], 90, np.max); lo30 = roll(d["l"], 30, np.min); hi30 = roll(d["h"], 30, np.max)
    return dict(W=d["c"] > wk, dd=d["c"] / hi90 - 1, lo=d["c"] / lo30, hi=d["c"] / hi30, big=hi30 / lo30)
def flt(U):
    B = U["BTCUSDT"][0]; bd = B[2][0]; CX = {s: ctx(S) for s, (S, _) in U.items()}; btc = dict(zip(bd["t"].tolist(), (bd["c"] > bd["mb"]).tolist()))
    def at(s, T):
        d = U[s][0][2][0]; i = int((T - d["t"][0]) // DAY) - 1; return CX[s], i, btc.get(int(d["t"][i]), False)
    def f(g): return lambda s, T: g(*at(s, T))
    return {"-": lambda s, T: True, "주봉흐름↑": f(lambda c, i, b: c["W"][i]), "주봉흐름↓": f(lambda c, i, b: not c["W"][i]), "BTC↑": f(lambda c, i, b: b), "BTC↓": f(lambda c, i, b: not b),
            "90일고점-60%↓": f(lambda c, i, b: c["dd"][i] <= -.6), "90일고점-30%안": f(lambda c, i, b: c["dd"][i] >= -.3), "주봉↑+BTC↑": f(lambda c, i, b: c["W"][i] and b), "주봉↓+BTC↓": f(lambda c, i, b: not c["W"][i] and not b),
            "30일 4배↑ 움직임": f(lambda c, i, b: c["big"][i] >= 4)}
def run(U):
    F = flt(U); R = []; cells = 0
    for nm in NAMES:
        side = -1 if nm[0] in "BD" else 1
        for fn, g in F.items():
            U2 = {s: (S, {nm: [(q, b) for q, b in ev[nm] if b and q < len(S[0]) and g(s, int(S[0][q]))]}) for s, (S, ev) in U.items()}
            for xn, x in (SX if side < 0 else LX).items():
                v = trades(U2, nm, x, side); z = st(v); cells += 1
                if z["n"] >= 100 and min(z["na"], z["nb"]) >= 30: R.append((nm, fn, xn, side, x, v, z))
    print("칸", cells, "표본 충분", len(R)); ok = [r for r in R if min(r[6]["a"], r[6]["b"]) > 0 and r[6]["top"] > 0]
    print("앞·최근 둘 다 + 이고 상위 2% 빼도 +:", len(ok))
    for nm, fn, xn, side, x, v, z in sorted(ok, key=lambda r: -min(r[6]["a"], r[6]["b"])):
        r = st(rnd(U, v, x, side, True, 4)); m = {}
        for y in v: m.setdefault(D.fromtimestamp(y[0] / 1000, Z.utc).strftime("%y-%m"), []).append(y[3])
        cp = cap(v, 5); print(f"{nm} | {fn} | {xn}: {z['n']}건 승{z['win']:.0f}% 건당{z['avg']:+.2f} 앞{z['a']:+.2f} 최근{z['b']:+.2f} 상위뺌{z['top']:+.2f} | 무작위{r['avg']:+.2f} 앞{r['a']:+.2f} 최근{r['b']:+.2f} | +인 달 {sum(np.mean(q) > 0 for q in m.values())}/{len(m)} | 동시5 {len(cp)}건 합 {10 * sum(y[3] for y in cp):+.0f} USDT")
    print("\n한쪽에서 고르고 다른 쪽에서 확인 (건수≥50, 칸마다 1등 5개)")
    for a, b, na in (("a", "b", "na"), ("b", "a", "nb")):
        for L in (1, -1):
            for r in sorted([r for r in R if r[3] == L and r[6][na] >= 50], key=lambda r: -r[6][a])[:5]: print(("앞→최근" if a == "a" else "최근→앞"), "LONG" if L > 0 else "SHORT", r[0], r[1], r[2], f"{r[6][a]:+.2f} → {r[6][b]:+.2f}")
def btw():
    t0 = int(D(2026, 6, 4, tzinfo=Z.utc).timestamp() * 1000); rows = {}
    while True:
        k = json.load(UR.urlopen(f"https://fapi.binance.com/fapi/v1/klines?symbol=BTWUSDT&interval=1h&limit=1500&startTime={t0}", timeout=20))
        for x in k: rows[int(x[0])] = [float(y) for y in x[1:6]]
        if len(k) < 1500: break
        t0 = int(k[-1][0]) + H
    t = np.array(sorted(rows))[:-1]; v = np.array([rows[x] for x in t]); ev, F = build(t, v); S = (t, v, F); f = lambda x: D.fromtimestamp(x / 1000 + 32400, Z.utc).strftime("%m-%d %H시")
    for nm in NAMES:
        side = -1 if nm[0] in "BD" else 1; xn = "손15/흐름(일봉 중단)" if side > 0 else "손15/익15"; w = trades({"BTW": (S, ev)}, nm, (LX if side > 0 else SX)[xn], side)
        print(f"{nm} [{xn}] {len(w)}건 합{sum(x[3] for x in w):+.0f}%:", " · ".join(f"{f(x[0])} {v[x[5], 0]:.3f} {x[3]:+.0f}%({x[4]})" for x in w))
if __name__ == "__main__":
    print("## BTW"); btw(); run(pickle.load(open(os.environ["TEMP"] + "/flowU.pkl", "rb")))
