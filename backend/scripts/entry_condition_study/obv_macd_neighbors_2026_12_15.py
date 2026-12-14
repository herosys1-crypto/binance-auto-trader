"""최종 SHORT(비트코인 OBV·MACD 약세 × 급등 뒤 약한 바닥 × 코인 OBV<평균·MACD히스토<0) 이웃 값 · 대조(OBV·MACD 반대) · 지금 신호 후보."""
from obv_macd_final_2026_12_15 import *
def sig(a):
    s, t, v, specs = a; T, e = SB.env(t, v); _, f = tfenv(t, v, 4); o = []
    if len(T) < 250: return o
    ob = f["ob"]; ns = {"__builtins__": {}}; e.update(ob=ob, oma=f["oma"], o10=sma(ob, 10), o30=sma(ob, 30), o50=sma(ob, 50), mac=f["mac"], h4=f["hist"])
    for k, (x, sl, tp, g) in specs.items():
        C = np.nan_to_num(eval(x, ns, e), nan=0).astype(bool); C &= np.array([g.get(int(y + 4 * H) // DAY, 0) == -1 for y in T]); free = -1
        for j in np.where(C & ~np.concatenate([[True], C[:-1]]))[0]:
            q = int((T[j] + 4 * H - t[0]) // H)
            if q <= free or q >= len(t): continue
            p, z = run(t, v, q, -1, sl, tp, None, 30); o.append((k, (int(t[q]), int(t[z]), s.split("#")[0], p, 720, q))); free = z
    return o
def X_(g=2, d=.7, near=.10, a=3, b=7, c="(ob < oma) & (h4 < 0)"): return f"(hi(h,120)/lo(l,180) >= {g}) & (lo(l,60) < hi(h,120)*{d}) & (since_hi(120) >= 6) & (c <= lo(l,60)*{1+near}) & (since_lo(60) >= {a*6}) & (since_lo(60) <= {b*6}) & {c}"
if __name__ == "__main__":
    U = universe(); G = {n: reg(U, n) for n in (10, 15, 20, 30, 50)}; L1 = reg(U, 20, 1); g = G[20]; S = {"기본": (X_(), .3, .3, g)}
    for n in (10, 15, 30, 50): S[f"비트 OBV평균 {n}일"] = (X_(), .3, .3, G[n])
    S["비트 하루 늦게"] = (X_(), .3, .3, L1)
    for k, x in {"급등 1.5배": X_(g=1.5), "급등 2.5배": X_(g=2.5), "급등 3배": X_(g=3), "조정 20%": X_(d=.8), "조정 40%": X_(d=.6), "저점 5%안": X_(near=.05), "저점 15%안": X_(near=.15), "저점 20%안": X_(near=.2), "저점 1~3일": X_(a=1, b=3), "저점 2~6일": X_(a=2, b=6), "저점 4~9일": X_(a=4, b=9), "코인 OBV평균 10": X_(c="(ob < o10) & (h4 < 0)"), "코인 OBV평균 30": X_(c="(ob < o30) & (h4 < 0)"), "코인 OBV평균 50": X_(c="(ob < o50) & (h4 < 0)"), "코인 OBV만": X_(c="(ob < oma)"), "코인 MACD만": X_(c="(h4 < 0)"), "반대: OBV>평균": X_(c="(ob > oma)"), "반대: OBV>평균·MACD>0": X_(c="(ob > oma) & (h4 > 0)")}.items(): S[k] = (x, .3, .3, g)
    for sl, tp in ((.15, .15), (.15, .3), (.2, .2), (.2, .3), (.3, .2), (.3, .4), (.4, .3)): S[f"손{sl*100:.0f}/익{tp*100:.0f}"] = (X_(), sl, tp, g)
    R = {}
    with Pool(10) as p:
        for o in p.imap_unordered(sig, [(s, t, v, S) for s, (t, v) in U.items()], 8):
            for k, w in o: R.setdefault(k, []).append(w)
    NOW = {f[:-5] for f in os.listdir("cache_1h_all")}
    for k, (_x, sl, tp, _g) in S.items():
        w = sorted(R.get(k, [])); p = np.array([x[3] for x in w]); XT2["S"]["손30/익30"] = (sl, tp, 30); c = ys(ctl(U, w, "S", "손30/익30")); a = ys([(x[0], x[3]) for x in w]); z = cap(w, 5); e = np.cumsum([y[3] * 10 for y in z])
        print(f"{k}: {len(w)}건 승{100*(p>0).mean():.0f}% 건당{p.mean():+.2f} ({fm(a)}) 무작위와 차 ({fm([x-y for x, y in zip(a, c)])}) | 동시5 {len(z)}건 {e[-1]:+,.0f} 낙폭 {(np.maximum.accumulate(e)-e).max():,.0f}", flush=True)
    w = sorted(R["기본"]); m = {}
    for x in w: m.setdefault(D.fromtimestamp(x[0] / 1000, Z.utc).strftime("%y-%m"), []).append(x[3])
    print("종목", len({x[2] for x in w}), "상폐", round(np.mean([x[3] for x in w if x[2] not in NOW]), 1), len([1 for x in w if x[2] not in NOW]), "보유 중앙 일", np.median([(x[1] - x[0]) / DAY for x in w]), "손절 비율", round(100 * np.mean([x[3] < -29 for x in w])), "달 건수 많은 순", [(a, len(q), round(np.mean(q), 1)) for a, q in sorted(m.items(), key=lambda z: -len(z[1]))[:8]], "나쁜 달", [(a, len(q), round(np.mean(q), 1)) for a, q in sorted(m.items(), key=lambda z: np.mean(z[1])) if len(q) >= 4][:4])
    for n in (3, 5, 10): z = cap(w, n); e = np.cumsum([y[3] * 10 for y in z]); print("동시", n, len(z), round(e[-1]), "낙폭", round((np.maximum.accumulate(e) - e).max()), fm(ys([(y[0], y[3]) for y in z])))
