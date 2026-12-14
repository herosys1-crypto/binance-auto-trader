"""사장님 12/15 「obv를 기준으로 macd 보조지표를 보고 다시 만들어줘」 — 연구 전용(주문 없음).
주 조건 = OBV 상태 8가지(LONG 4·SHORT 4) · 확인 = MACD 5가지 · 배경 3 · 봉 2(4시간·일봉) · 나가기 3(고정 2 + OBV·MACD 가 함께 반대로 돌 때).
2023~24 에서 고르고 2025~26 에서 확인. 669종(상장폐지 포함). 다음 1시간봉 시가 · 손절 먼저 · 왕복 0.2% · 1배 · 펀딩비 뺌."""
from surge_base_llm_study_2026_12_15 import *
from multiprocessing import Pool
LO = {"OL1 OBV 20평균 위로": "ob > oma", "OL2 OBV 먼저 신고점(가격은 아직)": "(op >= .98) & (pp < .85)", "OL3 가격 조정·OBV 버팀": "(pp <= .5) & (op >= .7)", "OL4 가격 바닥·OBV 높음": "(pp <= .2) & (op >= .4)"}
SO = {"OS1 OBV 20평균 아래로": "ob < oma", "OS2 OBV 먼저 신저점(가격은 아직)": "(op <= .02) & (pp > .15)", "OS3 가격 버팀·OBV 무너짐": "(pp >= .5) & (op <= .3)", "OS4 가격 고점·OBV 안 따라옴": "(pp >= .8) & (op <= .6)"}
MA = {"M0 안 봄": ("hist == hist", "hist == hist"), "M1 막 교차(3봉 안)": ("(hist > 0) & (lo(hist,4) < 0)", "(hist < 0) & (hi(hist,4) > 0)"), "M2 히스토그램 같은 쪽": ("hist > 0", "hist < 0"), "M3 히스토·MACD선 모두 같은 쪽": ("(hist > 0) & (mac > 0)", "(hist < 0) & (mac < 0)"), "M4 반대편에서 돌기 시작": ("(mac < 0) & (hist > prev(hist,1)) & (prev(hist,1) > prev(hist,2))", "(mac > 0) & (hist < prev(hist,1)) & (prev(hist,1) < prev(hist,2))")}
CT = {"전체": ("c == c", "c == c"), "급등 뒤(30일 2배↑)": ("big >= 2", "big >= 2"), "일봉 OBV도 같은 쪽": ("dob == 1", "dob == 0")}
XT = {"L": {"손15/익30": (.15, .30, 30), "손10/익20": (.10, .20, 20), "손15/지표반전": (.15, None, 60)}, "S": {"손15/익15": (.15, .15, 20), "손30/익30": (.30, .30, 30), "손15/지표반전": (.15, None, 30)}}
CELLS = [(tf, s, o, m, k) for tf in (4, 24) for s, O in (("L", LO), ("S", SO)) for o in O for m in MA for k in CT]
def tfenv(t, v, n, nn=60):
    T, Q = agg(t, v, n); c = Q[:, 3]; N = len(T)
    def rl(x, k, f):
        x = np.asarray(x, float); o = np.full(len(x), np.nan)
        if len(x) >= k: o[k - 1:] = f(W(x, k), -1)
        return o
    hi, lo = lambda x, k: rl(x, k, np.max), lambda x, k: rl(x, k, np.min); ob = np.cumsum(np.sign(np.diff(c, prepend=c[0])) * Q[:, 4]); mac = ema(c, 12) - ema(c, 26); pos = lambda x: (x - lo(x, nn)) / np.maximum(hi(x, nn) - lo(x, nn), 1e-30)
    b = 720 // n; e = dict(c=c, ob=ob, oma=sma(ob, 20), op=pos(ob), pp=pos(c), mac=mac / c, hist=(mac - ema(mac, 9)) / c, big=hi(Q[:, 1], b) / lo(Q[:, 2], b), hi=hi, lo=lo, prev=lambda x, k: np.concatenate([np.full(min(k, N), np.nan), np.asarray(x, float)[:max(0, N - k)]]))
    TD, QD = agg(t, v, 24); od = np.cumsum(np.sign(np.diff(QD[:, 3], prepend=QD[0, 3])) * QD[:, 4]); f = np.where(np.isfinite(sma(od, 20)), (od > sma(od, 20)).astype(float), np.nan); i = ((T + n * H - TD[0]) // DAY - 1).astype(int); e["dob"] = np.where(i >= 0, f[np.clip(i, 0, len(TD) - 1)], np.nan)
    return T, e
ev = lambda x, e: np.nan_to_num(eval(x, {"__builtins__": {}}, e), nan=0).astype(bool)
def coin(a):
    s, t, v = a; out = {}
    for tf in (4, 24):
        T, e = tfenv(t, v, tf)
        if len(T) < 70: continue
        warm = np.arange(len(T)) >= 65; mk = {x: ev(x, e) for p in list(MA.values()) + list(CT.values()) for x in p}; inv = {"L": ev("(ob < oma) & (hist < 0)", e), "S": ev("(ob > oma) & (hist > 0)", e)}; memo = {}
        for side, O in (("L", LO), ("S", SO)):
            sg = 1 if side == "L" else -1; z = 0 if side == "L" else 1; J = np.where(inv[side])[0]
            def go(j, xn):
                if (j, xn) in memo: return memo[j, xn]
                q = int((T[j] + tf * H - t[0]) // H); sl, tp, d = XT[side][xn]
                if q >= len(t): r = None
                elif tp: r = run(t, v, q, sg, sl, tp, None, d); r = r and (q, r[1], r[0])
                else:
                    k = np.searchsorted(J, j, "right"); x = int((T[J[k]] + tf * H - t[0]) // H) if k < len(J) else len(t); x = min(x, q + d * 24, len(t)); E = v[q, 0]; S = E * (1 - sg * sl); h = v[q:x, 2] <= S if sg > 0 else v[q:x, 1] >= S
                    if x <= q: r = None
                    elif h.any(): i = q + int(np.argmax(h)); p = min(v[i, 0], S) if sg > 0 else max(v[i, 0], S); r = (q, i, 100 * (sg * (p / E - 1) - COST))
                    else: p = v[x, 0] if x < len(t) else v[-1, 3]; r = (q, min(x, len(t) - 1), 100 * (sg * (p / E - 1) - COST))
                memo[j, xn] = r; return r
            for o in O:
                A = ev(O[o], e) & warm
                for m in MA:
                    B = A & mk[MA[m][z]]
                    for k in CT:
                        C = B & mk[CT[k][z]]; js = np.where(C & ~np.concatenate([[True], C[:-1]]))[0]
                        for xn in XT[side]:
                            free = -1; w = []
                            for j in js:
                                if int((T[j] + tf * H - t[0]) // H) <= free: continue
                                r = go(int(j), xn)
                                if r: w.append((int(t[r[0]]), int(t[r[1]]), s.split("#")[0], r[2], "", r[0])); free = r[1]
                            if w: out[tf, side, o, m, k, xn] = w
    return out
def collect(U):
    R = {}
    with Pool(10) as p:
        for o in p.imap_unordered(coin, [(s, t, v) for s, (t, v) in U.items()], 8):
            for k, w in o.items(): R.setdefault(k, []).extend(w)
    return {k: sorted(v) for k, v in R.items()}
def market(U):
    """같은 기간 시장 = 전 종목 하루 수익률의 가운데 평균(위아래 10% 뺌)을 이은 지수"""
    d = {}
    for s, (t, v) in U.items():
        T, Q = agg(t, v, 24); r = Q[1:, 3] / Q[:-1, 3] - 1
        for a, b in zip(T[1:], r): d.setdefault(int(a) // DAY, []).append(b)
    D0 = min(d); x = np.zeros(max(d) - D0 + 2)
    for k, a in d.items(): a = np.sort(a); n = len(a) // 10; x[k - D0 + 1] = np.log1p(a[n:len(a) - n].mean()) if len(a) >= 10 else 0
    L = np.cumsum(x); at = lambda T: np.interp(T / DAY - D0, np.arange(len(L)), L); return lambda a, b: 100 * (np.exp(at(b) - at(a)) - 1)
def sumup(w, side, mkt):
    a = np.array([(x[0], x[1], x[3]) for x in w]); sg = 1 if side == "L" else -1; ex = a[:, 2] - sg * mkt(a[:, 0], a[:, 1]); yr = 1970 + a[:, 0] / DAY / 365.2425; yr = yr.astype(int)
    return dict(n=len(a), win=100 * (a[:, 2] > 0).mean(), p=[a[yr == y, 2].mean() if (yr == y).sum() >= 15 else np.nan for y in (2023, 2024, 2025, 2026)], e=[ex[yr == y].mean() if (yr == y).sum() >= 15 else np.nan for y in (2023, 2024, 2025, 2026)], a=a[yr < 2025, 2].mean() if (yr < 2025).any() else np.nan, b=a[yr >= 2025, 2].mean() if (yr >= 2025).any() else np.nan, ea=ex[yr < 2025].mean() if (yr < 2025).any() else np.nan, eb=ex[yr >= 2025].mean() if (yr >= 2025).any() else np.nan, avg=a[:, 2].mean(), ex=ex)
fm = lambda x: "/".join("-" if np.isnan(i) else f"{i:+.1f}" for i in x)
def pr(k, z): print(f"{'일봉' if k[0] == 24 else '4시간'} {' · '.join(k[2:])}: {z['n']}건 승{z['win']:.0f}% 건당{z['avg']:+.2f} ({fm(z['p'])}) 시장뺌 ({fm(z['e'])})", flush=True)
if __name__ == "__main__":
    U = universe(); R = collect(U); pickle.dump(R, open(os.environ["TEMP"] + "/obvR.pkl", "wb")); mkt = market(U); Zs = {k: sumup(v, k[1], mkt) for k, v in R.items()}; Zs = {k: z for k, z in Zs.items() if z["n"] >= 150 and np.isfinite(z["a"]) and np.isfinite(z["b"])}; print("칸", len(Zs))
    for s in "LS":
        K = [k for k in Zs if k[1] == s]; a = np.array([(Zs[k]["ea"], Zs[k]["eb"], Zs[k]["a"], Zs[k]["b"]) for k in K]); print(f"\n##### {'LONG' if s == 'L' else 'SHORT'} 칸 {len(K)} · 앞뒤 상관(시장 뺌) {np.corrcoef(a[:, 0], a[:, 1])[0, 1]:.2f} · 네 해 건당 모두+ {sum(np.nanmin(Zs[k]['p']) > 0 for k in K)} · 네 해 시장뺌 모두+ {sum(np.nanmin(Zs[k]['e']) > 0 for k in K)}")
        print("-- OBV 상태별(MACD 안 봄·전체)")
        for k in K:
            if k[3].startswith("M0") and k[4] == "전체": pr(k, Zs[k])
        print("-- 2023~24 건당 상위 12 (2025~26 은 확인용)")
        for k in sorted([k for k in K if min(Zs[k]["a"], Zs[k]["ea"]) > 0], key=lambda k: -Zs[k]["a"])[:12]: pr(k, Zs[k])
        print("-- 건당·시장뺌 네 해 모두 +")
        for k in sorted([k for k in K if np.nanmin(Zs[k]["p"] + Zs[k]["e"]) > 0], key=lambda k: -np.nanmin(Zs[k]["p"] + Zs[k]["e"]))[:15]: pr(k, Zs[k])
