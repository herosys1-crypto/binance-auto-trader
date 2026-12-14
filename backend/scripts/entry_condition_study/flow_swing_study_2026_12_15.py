"""사장님 12/15 「BTW 같은 차트와 보조지표로 장기 흐름과 단기 조정·상승을 읽어 … 롱 시작 · 단기 조정 숏 · 장기 롱」 — 연구 전용(주문 없음).
큰 흐름 = 마감된 일봉(볼밴20·MA7·RSI6·MACD·OBV) · 작은 흐름 = 마감된 4시간봉 지표 4개(RSI14·MACD·OBV·CCI20). 진입 = 다음 1시간봉 시가 · 손절 먼저(같은 봉) · 왕복 0.2% · 1배(증거금 1,000 = 명목 1,000) · 펀딩비 뺌.
판정 자료에 미래 봉을 쓰지 않는다(일봉은 마감 뒤 첫 시각부터). 생존 편향: 지금 남아 있는 종목 위주."""
import json, os, sys, random, pickle, numpy as np
from datetime import datetime as D, timezone as Z
H = 3_600_000; DAY = 24 * H; CUT = int(D(2026, 3, 1, tzinfo=Z.utc).timestamp() * 1000); COST = .002
def load():
    out = {}
    for s in sorted({x[:-5] for d in ("cache_1h_old", "cache_1h_all") for x in os.listdir(d)}):
        r = {}
        for d in ("cache_1h_old", "cache_1h_all"):
            p = f"{d}/{s}.json"
            if os.path.exists(p): r.update({int(x[0]): [float(y) for y in x[1:6]] for x in json.load(open(p))})
        if len(r) < 24 * 60: continue
        t = np.array(sorted(r)); v = np.array([r[x] for x in t])
        br = np.where((np.diff(t) != H) | (np.abs(v[1:, 0] / v[:-1, 3] - 1) > .5))[0]      # 빈 곳·가격 단절 뒤만 쓴다
        if len(br): t, v = t[br[-1] + 1:], v[br[-1] + 1:]
        if len(t) >= 24 * 60: out[s] = (t, v)
    return out
def ema(x, n):
    k = 2 / (n + 1); o = np.empty(len(x)); e = x[0]
    for i, y in enumerate(x): e = e + k * (y - e); o[i] = e
    return o
def sma(x, n):
    c = np.cumsum(np.insert(x, 0, 0.)); o = np.full(len(x), np.nan); o[n - 1:] = (c[n:] - c[:-n]) / n; return o
def rsi(c, n):
    d = np.diff(c, prepend=c[0]); u, w = np.maximum(d, 0), np.maximum(-d, 0); o = np.full(len(c), 50.); g = l = 0.
    for i in range(1, len(c)):
        if i <= n: g += u[i] / n; l += w[i] / n
        else: g = (g * (n - 1) + u[i]) / n; l = (l * (n - 1) + w[i]) / n
        if i >= n: o[i] = 100 - 100 / (1 + g / l) if l else 100.
    return o
def agg(t, v, n):
    a = int(np.argmax(t % (n * H) == 0)); m = (len(t) - a) // n; q = v[a:a + m * n].reshape(m, n, 5)
    return t[a:a + m * n:n], np.stack([q[:, 0, 0], q[:, :, 1].max(1), q[:, :, 2].min(1), q[:, -1, 3], q[:, :, 4].sum(1)], 1)
def feats(t, v):
    c = v[:, 3]; m = ema(c, 12) - ema(c, 26); hist = m - ema(m, 9); d = np.sign(np.diff(c, prepend=c[0])); obv = np.cumsum(d * v[:, 4]); mb = sma(c, 20)
    sd = np.sqrt(np.maximum(sma(c * c, 20) - mb ** 2, 0)); tp = v[:, 1:4].mean(1)
    return dict(t=t, o=v[:, 0], h=v[:, 1], l=v[:, 2], c=c, hist=hist, obv=obv > sma(obv, 20), mb=mb, up=mb + 2 * sd, ma7=sma(c, 7), r6=rsi(c, 6), r14=rsi(c, 14), cci=tp > sma(tp, 20))
def roll(x, n, f): return np.array([f(x[max(0, i - n + 1):i + 1]) for i in range(len(x))])
def build(t, v):
    """→ {이름: [1시간봉 위치…]} · 일봉 사건은 일봉 마감 다음 시각, 4시간 사건은 4시간봉 마감 다음 시각"""
    d = feats(*agg(t, v, 24)); f = feats(*agg(t, v, 4)); n = len(d["t"]); pos = lambda x: int((x - t[0]) // H)
    if n < 45: return {}, None
    up = (d["c"] > d["mb"]) & (np.concatenate([[False] * 3, d["mb"][3:] > d["mb"][:-3]])) ; hist = d["hist"]
    lowr = roll(d["r6"], 10, np.min); hir = roll(d["r6"], 4, np.max); lo5 = roll(d["r6"], 5, np.min)
    rng = roll(d["h"], 30, np.max) / roll(d["l"], 30, np.min); big = rng >= 2.5
    ev = {k: [] for k in NAMES}; P = lambda i: pos(d["t"][i] + DAY)
    new = lambda x: np.concatenate([[False], x[1:] & ~x[:-1]])
    conds = {"A1 일봉 MACD 양전환+OBV": new(hist > 0) & d["obv"], "A2 일봉 중단선 돌파+OBV": new(d["c"] > d["mb"]) & d["obv"],
             "A3 과매도 뒤 MA7 회복+OBV": new((d["c"] > d["ma7"]) & d["obv"]) & (lowr < 30), "A4 과매도 뒤 MACD 양전환": new(hist > 0) & (lowr < 30)}
    for k, x in conds.items(): ev[k] = [(P(i), bool(big[i])) for i in np.where(x)[0] if i >= 40]
    ev["B4 과열 뒤 일봉 MA7 이탈"] = [(P(i), bool(big[i])) for i in np.where(new(d["c"] < d["ma7"]) & up & (roll(d["r6"], 6, np.max) >= 80))[0] if i >= 40]
    ev["C4 조정 뒤 일봉 MA7 회복"] = [(P(i), bool(big[i])) for i in np.where(new(d["c"] > d["ma7"]) & up & (lo5 <= 50))[0] if i >= 40]
    bull = (f["r14"] > 50).astype(int) + (f["hist"] > 0) + f["obv"] + f["cci"]; nb, nu = new(bull == 0), new(bull == 4); n3 = new(bull <= 1)
    di = (f["t"] + 4 * H - d["t"][0]) // DAY - 1                                                        # 마지막으로 마감된 일봉
    for j in range(60, len(f["t"])):
        i = int(di[j])
        if i < 40 or i >= n: continue
        q = (pos(f["t"][j] + 4 * H), bool(big[i]))
        if up[i]:
            if nb[j] and hir[i] >= 80: ev["B1 과열 뒤 4h 4개 약세"].append(q)
            if n3[j] and hir[i] >= 80: ev["B2 과열 뒤 4h 3개 약세"].append(q)
            if nb[j] and hir[i] >= 80 and f["c"][j] > d["ma7"][i]: ev["B3 B1+아직 MA7 위"].append(q)
            if nu[j]:
                ev["C1 상승흐름 4h 4개 강세"].append(q)
                if lo5[i] <= 50: ev["C2 조정(RSI≤50) 뒤 4h 강세"].append(q)
                if roll5(d["c"] < d["ma7"], i): ev["C3 조정(MA7 아래) 뒤 4h 강세"].append(q)
        elif nb[j] and hist[i] < 0 and d["c"][i] < d["mb"][i]: ev["D 하락흐름 4h 4개 약세 숏"].append(q)
    return ev, (d, f, bull)
roll5 = lambda x, i: bool(x[max(0, i - 4):i + 1].any())
NAMES = ["A1 일봉 MACD 양전환+OBV", "A2 일봉 중단선 돌파+OBV", "A3 과매도 뒤 MA7 회복+OBV", "A4 과매도 뒤 MACD 양전환", "B1 과열 뒤 4h 4개 약세", "B2 과열 뒤 4h 3개 약세", "B3 B1+아직 MA7 위", "B4 과열 뒤 일봉 MA7 이탈",
         "C1 상승흐름 4h 4개 강세", "C2 조정(RSI≤50) 뒤 4h 강세", "C3 조정(MA7 아래) 뒤 4h 강세", "C4 조정 뒤 일봉 MA7 회복", "D 하락흐름 4h 4개 약세 숏"]
LX = {"손15/익30": (.15, .30, None, 60), "손10/익20": (.10, .20, None, 60), "손15/흐름(일봉 중단)": (.15, None, "mb", 90), "손15/흐름(일봉 MA7)": (.15, None, "ma7", 90), "손15/고점-25%": (.15, None, .25, 90)}
SX = {"손10/익10": (.10, .10, None, 20), "손15/익15": (.15, .15, None, 20), "손15/익25": (.15, .25, None, 30), "손10/익20": (.10, .20, None, 30), "손15/4h 강세전환": (.15, None, "4h", 20)}
def sim(S, q, side, x):
    """→ (수익 %, 끝 위치, 이유). side +1 LONG / −1 SHORT"""
    t, v, (d, f, bull) = S; sl, tp, tr, md = x
    if q >= len(t): return None
    e = v[q, 0]; end = min(len(t), q + md * 24); h, l, c = v[q:end, 1], v[q:end, 2], v[q:end, 3]
    adv, fav = (l, h) if side > 0 else (h, l); S_ = e * (1 - side * sl)
    hit = (l <= S_) if side > 0 else (h >= S_); a = int(np.argmax(hit)) if hit.any() else 10 ** 9; b = 10 ** 9; px = None
    if tp: T = e * (1 + side * tp); z = (h >= T) if side > 0 else (l <= T); b = int(np.argmax(z)) if z.any() else b; px = T
    elif tr in ("mb", "ma7"):
        i0 = int((t[q] - d["t"][0]) // DAY)                                                              # 진입한 날의 일봉부터
        for i in range(i0, len(d["t"])):
            k = int((d["t"][i] + DAY - t[0]) // H) - q
            if k >= end - q: break
            if k > 0 and d["c"][i] < d[tr][i]: b, px = k, v[q + k, 0]; break
        if a == b: a += 1                                                                               # 시가 청산이 그 봉 손절보다 먼저
    elif tr == "4h":
        j0 = int((t[q] - f["t"][0]) // (4 * H))
        for j in range(j0, len(f["t"])):
            k = int((f["t"][j] + 4 * H - t[0]) // H) - q
            if k >= end - q: break
            if k > 0 and bull[j] == 4: b, px = k, v[q + k, 0]; break
        if a == b: a += 1
    elif tr:
        pk = np.maximum.accumulate(np.concatenate([[e], h[:-1]])); z = (l <= pk * (1 - tr)) & (pk * (1 - tr) > S_)
        if z.any(): b = int(np.argmax(z)); px = min(pk[b] * (1 - tr), v[q + b, 0])
    if a <= b and a < 10 ** 9: p = (min(v[q + a, 0], S_) if side > 0 else max(v[q + a, 0], S_)); k, w = a, "손절"
    elif b < 10 ** 9: p, k, w = px, b, "익절" if tp else "흐름"
    else:
        p, k, w = c[-1], len(c) - 1, "기한"
        if q + md * 24 > len(t): w = "진행중"
    return 100 * (side * (p / e - 1) - COST), q + k, w
def trades(U, name, x, side, big=None, only=None):
    out = []
    for s, (S, ev) in U.items():
        if only and s not in only: continue
        free = -1
        for q, b in ev[name]:
            if q <= free or (big and not b): continue
            z = sim(S, q, side, x)
            if z: out.append((int(S[0][q]), int(S[0][min(z[1], len(S[0]) - 1)]), s, z[0], z[2], q)); free = z[1]
    return sorted(out)
def cap(v, n):
    act, o = [], []
    for x in v:
        act = [a for a in act if a > x[0]]
        if len(act) < n: act.append(x[1]); o.append(x)
    return o
def st(v):
    p = np.array([x[3] for x in v]) if v else np.zeros(0)
    if not len(p): return dict(n=0, win=0, avg=0, a=0, b=0, na=0, nb=0, top=0)
    a = np.array([x[3] for x in v if x[0] < CUT]); b = np.array([x[3] for x in v if x[0] >= CUT]); k = max(1, len(p) // 50)
    return dict(n=len(p), win=100 * (p > 0).mean(), avg=p.mean(), a=a.mean() if len(a) else 0, b=b.mean() if len(b) else 0, na=len(a), nb=len(b), top=np.sort(p)[:-k].mean() if len(p) > k else 0)
def rnd(U, v, x, side, big, m=3, seed=7):
    """같은 시각 · 같은 조건(변동 큰 종목이면 그중) 무작위 종목"""
    R = random.Random(seed); out = []; ks = list(U)
    for T, _, s, *_ in v:
        g = 0
        for _ in range(60):
            o = R.choice(ks); S, _e = U[o]; q = int((T - S[0][0]) // H)
            if o == s or q < 24 * 40 or q >= len(S[0]): continue
            if big:
                i = int((T - S[2][0]["t"][0]) // DAY) - 1; d = S[2][0]
                if i < 30 or i >= len(d["t"]) or d["h"][i - 29:i + 1].max() / d["l"][i - 29:i + 1].min() < 2.5: continue
            out.append((T, T, o, sim(S, q, side, x)[0], "", q)); g += 1
            if g == m: break
    return out
def universe():
    U = {}
    for s, (t, v) in load().items():
        ev, F = build(t, v)
        if F: U[s] = ((t, v, F), ev)
    return U
if __name__ == "__main__":
    U = universe(); pickle.dump(U, open(os.environ["TEMP"] + "/flowU.pkl", "wb")); ts = [S[0][0][0] for S in U.values()]
    print("종목", len(U), "기간", D.fromtimestamp(min(ts) / 1000, Z.utc).date(), "~", D.fromtimestamp(max(S[0][0][-1] for S in U.values()) / 1000, Z.utc).date(), "BTW" , "BTWUSDT" in U)
    for big in (False, True):
        print("\n#####", "30일 고저 2.5배↑ 종목만(BTW 같은)" if big else "전체 종목")
        for nm in NAMES:
            side = -1 if nm[0] in "BD" else 1
            for xn, x in (SX if side < 0 else LX).items():
                v = trades(U, nm, x, side, big); z = st(v)
                if z["n"] < 30: print(nm, xn, "표본", z["n"]); continue
                r = st(rnd(U, v if len(v) < 1500 else random.Random(1).sample(v, 1500), x, side, big, 2))
                print(f"{'★' if min(z['a'], z['b'], z['top']) > 0 and z['a'] > r['a'] and z['b'] > r['b'] else ' '}{nm:24s} {xn:16s} {z['n']:5d}건 승{z['win']:3.0f}% 건당{z['avg']:+6.2f}% 앞{z['a']:+6.2f}({z['na']}) 최근{z['b']:+6.2f}({z['nb']}) 상위2%뺌{z['top']:+6.2f} | 무작위 {r['avg']:+6.2f} 앞{r['a']:+6.2f} 최근{r['b']:+6.2f}", flush=True)
