"""flow_swing 3차 — 「상승 흐름 + 조정 + 4시간 4개 강세 + 90일 고점 근처」 LONG 이 우연인지: 이웃 칸 · 슬리피지 · 달 단위 다시 뽑기 · 신호만 뺀 대조 · 분할(절반 익절+절반 흐름) · BTW."""
import pickle, flow_swing_study_2026_12_15 as F, flow_swing_filters_2026_12_15 as G
from flow_swing_study_2026_12_15 import *
U = pickle.load(open(os.environ["TEMP"] + "/flowU.pkl", "rb")); CX = {s: G.ctx(S) for s, (S, _) in U.items()}
def idx(s, T): return int((T - U[s][0][2][0]["t"][0]) // DAY) - 1
def pick(nm, dd, big):
    o = {}
    for s, (S, ev) in U.items():
        c = CX[s]; w = []
        for q, _ in ev[nm]:
            if q < len(S[0]):
                i = idx(s, int(S[0][q]))
                if c["dd"][i] >= -dd and c["big"][i] >= big: w.append((q, True))
        o[s] = (S, {nm: w})
    return o
def line(v, tag):
    z = st(v); m = {}
    for y in v: m.setdefault(D.fromtimestamp(y[0] / 1000, Z.utc).strftime("%y-%m"), []).append(y[3])
    ks = list(m); R = random.Random(5); bs = sorted(np.mean(sum((m[R.choice(ks)] for _ in ks), [])) for _ in range(2000)) if ks else [0] * 2000
    print(f"{tag}: {z['n']}건 · 종목 {len({y[2] for y in v})} · 승{z['win']:.0f}% 건당{z['avg']:+.2f} 앞{z['a']:+.2f}({z['na']}) 최근{z['b']:+.2f}({z['nb']}) 상위뺌{z['top']:+.2f} · 달 +{sum(np.mean(q) > 0 for q in m.values())}/{len(m)} · 달 다시뽑기 90% [{bs[100]:+.2f}, {bs[1899]:+.2f}] 0이하 {100 * np.mean(np.array(bs) <= 0):.0f}%"); return z
N = "C3 조정(MA7 아래) 뒤 4h 강세"; X = (.15, .30, None, 60)
print("## 이웃 칸 (손15/익30)")
for dd in (.2, .25, .3, .35, .4, .5):
    for big in (2, 2.5, 3, 4): z = st(trades(pick(N, dd, big), N, X, 1)); print(f"고점 -{dd*100:.0f}%안·{big}배↑ {z['n']}건 {z['avg']:+.2f} 앞{z['a']:+.2f} 최근{z['b']:+.2f}", end=" | ")
    print()
B = pick(N, .3, 2.5); print("## 손절·익절 이웃")
for sl in (.08, .10, .12, .15, .20, .25):
    for tp in (.15, .20, .30, .40, .60): z = st(trades(B, N, (sl, tp, None, 60), 1)); print(f"손{sl*100:.0f}/익{tp*100:.0f} {z['avg']:+.2f}({z['a']:+.1f}/{z['b']:+.1f})", end=" | ")
    print()
v = trades(B, N, X, 1); print("## 기본"); line(v, "손15/익30")
for sp in (.005, .01): line([(a, b, s, p - 100 * sp * 2, w, q) for a, b, s, p, w, q in v], f"슬리피지 편도 {sp*100:.1f}%")
for n in ("C1 상승흐름 4h 4개 강세", "C2 조정(RSI≤50) 뒤 4h 강세", "C4 조정 뒤 일봉 MA7 회복", "A2 일봉 중단선 돌파+OBV"): line(trades(pick(n, .3, 2.5), n, X, 1), n)
R = random.Random(3); c1, c2 = [], []                                          # 대조 ① 같은 조건 종목·같은 시각, 신호 없음 ② 같은 종목 · 상승흐름 · 고점근처 아무 시각
pool = {}
for s, (S, _) in U.items():
    d = S[2][0]; c = CX[s]; up = (d["c"] > d["mb"]) & np.concatenate([[False] * 3, d["mb"][3:] > d["mb"][:-3]])
    ok = [i for i in range(40, len(d["t"])) if up[i] and c["dd"][i] >= -.3 and c["big"][i] >= 2.5]
    for i in ok: pool.setdefault(int(d["t"][i]) + DAY, []).append(s)
P = [(T, s) for T, l in pool.items() for s in l]
for T, s in P:
    S = U[s][0]; q = int((T - S[0][0]) // H)
    if q < len(S[0]): z = sim(S, q, 1, X); c1.append((T, T, s, z[0], "", q))
line(sorted(c1), "대조: 같은 조건인 날 전부(4h 신호 없이)")
print("## 나가는 법"); 
for xn, x in {**LX, "손15/익60": (.15, .6, None, 90), "손15/익100": (.15, 1., None, 120)}.items(): line(trades(B, N, x, 1), xn)
h = []
for s, (S, ev) in B.items():
    free = -1
    for q, _ in ev[N]:
        if q <= free: continue
        a = sim(S, q, 1, (.15, .30, None, 60)); b = sim(S, q, 1, LX["손15/흐름(일봉 중단)"]); h.append((int(S[0][q]), 0, s, (a[0] + b[0]) / 2, "", q)); free = max(a[1], b[1])
line(sorted(h), "절반 +30% 익절 · 절반 일봉 중단선까지")
for n in (3, 5, 10): c = cap(v, n); e = np.cumsum([y[3] * 10 for y in c]); print(f"동시 {n}: {len(c)}건 합 {e[-1]:+,.0f} USDT · 최대 낙폭 {(np.maximum.accumulate(e) - e).max():,.0f}")
g = sorted([y[3] for y in v if y[4] == "손절"]); L = m = 0
for y in v: L = L + 1 if y[3] <= 0 else 0; m = max(m, L)
print("손절", len(g), "최대 연속 손실", m, "BTW:", [(D.fromtimestamp(y[0]/1000,Z.utc).strftime("%m-%d %H"), round(y[3],1), y[4]) for y in v if y[2] == "BTWUSDT"])
