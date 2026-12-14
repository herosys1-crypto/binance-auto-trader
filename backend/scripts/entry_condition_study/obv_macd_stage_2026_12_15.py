"""OBV(주) + MACD(확인) 단계 규칙: LONG 시작 · 조정 SHORT · 재상승 LONG · 무너짐 SHORT. 일봉 OBV 로 큰 흐름, 4시간 OBV·MACD 로 방아쇠. 비트코인도 같은 잣대(OBV>20평균 & MACD>0).
D* = 마지막 마감 일봉. 대조 = 같은 시각 무작위 종목 · 같은 손절 · 같은 보유/익절."""
from obv_macd_study_2026_12_15 import *
def denv(t, v, n=4):
    T, e = tfenv(t, v, n); TD, d = tfenv(t, v, 24); i = ((T + n * H - TD[0]) // DAY - 1).astype(int); g = lambda x: np.where(i >= 60, np.asarray(x, float)[np.clip(i, 0, len(TD) - 1)], np.nan)
    e.update(Dob=g(d["ob"] > d["oma"]), Dop=g(d["op"]), Dpp=g(d["pp"]), Dh=g(d["hist"]), Dh1=g(d["prev"](d["hist"], 1)), Dm=g(d["mac"]), Dbig=g(np.nan_to_num(d["big"])), Dopmin=g(d["lo"](d["op"], 10)), any_=lambda x, k: np.nan_to_num(e["hi"](np.asarray(x, float), k), nan=0) > 0); return T, e
UP, DN = "(ob > oma) & (hist > 0)", "(ob < oma) & (hist < 0)"
RU = {"L": {
 "① LONG 시작: OBV가 가격보다 먼저(차 40%p↑)+일봉MACD>0": f"(Dop - Dpp >= .4) & (Dob == 1) & (Dh > 0) & {UP}",
 "①b 차 30%p": f"(Dop - Dpp >= .3) & (Dob == 1) & (Dh > 0) & {UP}", "①c 차 50%p": f"(Dop - Dpp >= .5) & (Dob == 1) & (Dh > 0) & {UP}",
 "①d 급등 뒤만": f"(Dop - Dpp >= .3) & (Dob == 1) & (Dh > 0) & (Dbig >= 1.6) & {UP}",
 "③ 재상승: 급등·일봉OBV 80%↑ 버팀·4h 약세 뒤 강세": f"(Dbig >= 2) & (Dop >= .8) & (Dpp <= .75) & any_({DN}, 12) & {UP}",
 "③b OBV 70%↑": f"(Dbig >= 2) & (Dop >= .7) & (Dpp <= .75) & any_({DN}, 12) & {UP}", "③c OBV 90%↑": f"(Dbig >= 2) & (Dop >= .9) & (Dpp <= .75) & any_({DN}, 12) & {UP}",
 "③d 급등 조건 1.5배": f"(Dbig >= 1.5) & (Dop >= .8) & (Dpp <= .75) & any_({DN}, 12) & {UP}",
 "③e +일봉 MACD선>0": f"(Dbig >= 2) & (Dop >= .8) & (Dpp <= .75) & (Dm > 0) & any_({DN}, 12) & {UP}",
 "P POWER형(급등·일봉OBV 40%↓)에서 4h 강세 LONG": f"(Dbig >= 2) & (Dop <= .4) & (Dpp >= .3) & {UP}"},
 "S": {
 "② 조정 숏: 급등·일봉OBV 버팀·4h 약세": f"(Dbig >= 2) & (Dop >= .8) & (Dh < Dh1) & {DN}",
 "④ 무너짐 숏: 급등·일봉OBV 40%↓·가격 30%↑·4h 약세": f"(Dbig >= 2) & (Dop <= .4) & (Dpp >= .3) & {DN}",
 "④b OBV 30%↓": f"(Dbig >= 2) & (Dop <= .3) & (Dpp >= .3) & {DN}", "④c OBV 20%↓": f"(Dbig >= 2) & (Dop <= .2) & (Dpp >= .3) & {DN}",
 "④d OBV가 가격보다 30%p↓": f"(Dbig >= 2) & (Dpp - Dop >= .3) & {DN}", "④e 급등 1.5배": f"(Dbig >= 1.5) & (Dop <= .4) & (Dpp >= .3) & {DN}", "④f 급등 3배": f"(Dbig >= 3) & (Dop <= .4) & (Dpp >= .3) & {DN}",
 "④g +일봉 MACD 꺾임": f"(Dbig >= 2) & (Dop <= .4) & (Dpp >= .3) & (Dh < Dh1) & {DN}"}}
XT2 = {"L": {"손15/익30": (.15, .30, 30), "손15/익60": (.15, .60, 60), "손15/일봉지표반전": (.15, None, 90)}, "S": {"손15/익15": (.15, .15, 20), "손30/익30": (.30, .30, 30), "손15/4h지표반전": (.15, None, 20)}}
RG = ("안 봄", "BTC 강세", "BTC 약세"); BT = {}
def hold(v, q, x, sg, sl):
    E = v[q, 0]; S = E * (1 - sg * sl); x = min(x, len(v)); h = v[q:x, 2] <= S if sg > 0 else v[q:x, 1] >= S
    if h.any(): i = q + int(np.argmax(h)); return (min(v[i, 0], S) if sg > 0 else max(v[i, 0], S)), i
    return (v[x, 0] if x < len(v) else v[-1, 3]), min(x, len(v) - 1)
def coin2(a):
    s, t, v, (bt, bg) = a; T, e = denv(t, v); out = {}
    if len(T) < 400: return out
    rg = bg[np.clip(np.searchsorted(bt, T + 4 * H, "right") - 1, 0, len(bt) - 1)]; J = {"L": np.where(ev("(Dob == 0) & (Dh < 0)", e))[0], "S": np.where(ev(UP, e))[0]}
    for side in "LS":
        sg = 1 if side == "L" else -1
        for n, x in RU[side].items():
            C = ev(x, e)
            for r in RG:
                B = C if r == RG[0] else C & (rg == (1 if r == RG[1] else -1)); js = np.where(B & ~np.concatenate([[True], B[:-1]]))[0]
                for xn, (sl, tp, d) in XT2[side].items():
                    free = -1; w = []
                    for j in js:
                        q = int((T[j] + 4 * H - t[0]) // H)
                        if q <= free or q >= len(t): continue
                        if tp: p, k = run(t, v, q, sg, sl, tp, None, d); hd = d * 24
                        else:
                            i = np.searchsorted(J[side], j, "right"); m = int((T[J[side][i]] + 4 * H - t[0]) // H) if i < len(J[side]) else len(t); m = min(m, q + d * 24); P, k = hold(v, q, m, sg, sl); p = 100 * (sg * (P / v[q, 0] - 1) - COST); hd = m - q
                        w.append((int(t[q]), int(t[k]), s.split("#")[0], p, hd, q)); free = k
                    if w: out[side, n, r, xn] = w
    return out
def btcreg(U):
    t, v = U["BTCUSDT"]; T, e = tfenv(t, v, 24); return T + DAY, np.where(ev("(ob > oma) & (hist > 0)", e), 1, np.where(ev("(ob < oma) & (hist < 0)", e), -1, 0))
def ctl(U, w, side, xn, m=2, cap_=1200):
    R = random.Random(3); ks = list(U); sl, tp, d = XT2[side][xn]; sg = 1 if side == "L" else -1; o = []
    for T, _, _s, _p, hd, _q in (w if len(w) <= cap_ else R.sample(w, cap_)):
        g = 0
        for _ in range(40):
            t, v = U[R.choice(ks)]; q = int((T - t[0]) // H)
            if q < 720 or q >= len(t): continue
            if tp: p = run(t, v, q, sg, sl, tp, None, d)[0]
            else: P, _k = hold(v, q, q + hd, sg, sl); p = 100 * (sg * (P / v[q, 0] - 1) - COST)
            o.append((T, p)); g += 1
            if g == m: break
    return o
def ys(a): y = np.array([D.fromtimestamp(x / 1000, Z.utc).year for x, _ in a]); p = np.array([b for _, b in a]); return [p[y == k].mean() if (y == k).sum() >= 10 else np.nan for k in (2023, 2024, 2025, 2026)]
def build_all(U, f=coin2):
    R = {}; b = btcreg(U)
    with Pool(10) as p:
        for o in p.imap_unordered(f, [(s, t, v, b) for s, (t, v) in U.items()], 8):
            for k, w in o.items(): R.setdefault(k, []).extend(w)
    return {k: sorted(v) for k, v in R.items()}
def rep(U, k, w):
    p = np.array([x[3] for x in w]); c = ctl(U, w, k[0], k[3]); a, b = ys([(x[0], x[3]) for x in w]), ys(c); n = [sum(1 for x in w if D.fromtimestamp(x[0] / 1000, Z.utc).year == y) for y in (2023, 2024, 2025, 2026)]; d = [x - y for x, y in zip(a, b)]
    print(f"{'★' if np.nanmin(a) > 0 and np.nanmin(d) > 0 else '○' if p.mean() > 0 and np.nanmin(d) > 0 else ' '} {k[1]} | {k[2]} | {k[3]}: {len(p)}건 승{100*(p>0).mean():.0f}% 건당{p.mean():+.2f} ({fm(a)}) n{n} 무작위와 차 {p.mean()-np.mean([x[1] for x in c]):+.2f} ({fm(d)})", flush=True); return a, d
if __name__ == "__main__":
    U = universe(); R = build_all(U); pickle.dump(R, open(os.environ["TEMP"] + "/stageR.pkl", "wb"))
    for side in "LS":
        for n in RU[side]:
            for r in RG:
                for xn in XT2[side]:
                    w = R.get((side, n, r, xn), [])
                    if len(w) >= 60: rep(U, (side, n, r, xn), w)
    b = btcreg(U)
    for s in ("BTWUSDT", "POWERUSDT"):
        z = np.load(os.environ["TEMP"] + f"/{s}.npz"); o = coin2((s, z["t"], z["v"], b)); print("\n##", s)
        for k, w in o.items():
            if k[2] == "안 봄" and k[3] in ("손15/일봉지표반전", "손30/익30") and k[1].split()[0] in ("①", "②", "③", "④", "P"): print(" ", k[1].split(":")[0], k[3], [(D.fromtimestamp(x[0] / 1000, Z.utc).strftime("%m-%d %H"), round(float(z["v"][x[5], 0]), 4), round(float(x[3]), 1)) for x in w])
