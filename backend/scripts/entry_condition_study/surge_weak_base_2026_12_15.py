"""「급등 → 조정 → 며칠 된 저점 바로 위에서 힘없이 머묾」 SHORT: 이웃 값·시장 몫 뺀 초과·동시 보유·손절/익절·BTW/POWER."""
from surge_base_llm_study_2026_12_15 import *
U = ready(); ks = list(U); BM = {}; R0 = random.Random(4); NOW = {f[:-5] for f in os.listdir("cache_1h_all")}
def bench(day, sl, tp, dd):
    k = (day, sl, tp, dd)
    if k not in BM:
        R = random.Random(day); o = []
        for s in R.sample(ks, 120):
            t, w, _ = U[s]; i = int((day * DAY + 12 * H - t[0]) // H)
            if 720 <= i < len(t) - 24: o.append(run(t, w, i, -1, sl, tp, None, dd)[0])
            if len(o) >= 30: break
        BM[k] = np.mean(o) if len(o) >= 10 else np.nan
    return BM[k]
def rule(near=.10, a=3, b=7, g=2, d=.7, extra=(), sl=.30, tp=.30, days=30, name="x"):
    return R_(name, "S", [f"hi(h,120)/lo(l,180) >= {g}", f"lo(l,60) < hi(h,120)*{d}", "since_hi(120) >= 6", f"c <= lo(l,60)*{1+near}", f"since_lo(60) >= {a*6}", f"since_lo(60) <= {b*6}"] + list(extra), str(sl), str(tp), None, days)
def res(r):
    v = trades(U, r); sl, tp = float(r["sl"]), float(r["tp"]); x = [(y[0], 0, y[2], y[3] - bench(y[0] // DAY, sl, tp, r["days"]), "", 0) for y in v]; return v, [y for y in x if np.isfinite(y[3])]
f = lambda v: "/".join(f"{np.mean(a):+.1f}" if len(a) >= 10 else "-" for a in Y(v).values())
def line(t, r):
    v, x = res(r); p = np.array([y[3] for y in v])
    if len(p) < 40: print(t, "표본", len(p)); return v, x
    print(f"{t}: {len(p)}건 승{100*(p>0).mean():.0f}% 건당{p.mean():+.2f} ({f(v)}) | 시장 뺀 초과 {np.mean([y[3] for y in x]):+.2f} ({f(x)})", flush=True); return v, x
if __name__ == "__main__":
    print("## 저점과의 거리 × 저점 나이")
    for n in (.05, .10, .15, .2):
        for a, b in ((1, 3), (3, 7), (3, 9), (5, 10)): line(f"저점+{n*100:.0f}%안 · {a}~{b}일", rule(n, a, b))
    print("## 급등·조정"); 
    for g in (1.5, 2, 2.5, 3): line(f"급등 {g}배", rule(g=g))
    for d in (.8, .6, .5): line(f"조정 {100*(1-d):.0f}%", rule(d=d))
    print("## 손절·익절")
    for sl, tp in ((.15, .15), (.15, .3), (.2, .2), (.2, .4), (.3, .2), (.3, .5), (.4, .3)): line(f"손{sl*100:.0f}/익{tp*100:.0f}", rule(sl=sl, tp=tp))
    print("## 조건 더하기")
    for t, e in (("밴드≤12%", ("bw <= 12",)), ("hist<0", ("hist < 0",)), ("20선 아래", ("c < mb",)), ("저점 이탈 순간", ("c < mb", "c < prev(lo(c,12),1)")), ("일봉20선 아래", ("c < D_mb",))): line(t, rule(extra=e))
    print("## 기본"); v, x = line("기본", rule()); b, bx = boot(v), boot(x); print(f"달 다시뽑기 90%: 건당[{b[0]:+.1f},{b[1]:+.1f}] +달{b[3]}/{b[4]} · 초과[{bx[0]:+.1f},{bx[1]:+.1f}] 0이하{bx[2]:.0f}% +달{bx[3]}/{bx[4]}")
    w = [y[3] for y in v if y[2] not in NOW]; print("상장폐지", len(w), round(np.mean(w), 2)); p = np.sort([y[3] for y in v]); print("상위2%뺌", round(p[:-len(p) // 50].mean(), 2), "밀림0.5%", round(p.mean() - 1, 2), "1%", round(p.mean() - 2, 2))
    for n in (3, 5, 10, 20): c = cap(v, n); e = np.cumsum([y[3] * 10 for y in c]); print(f"동시 {n}: {len(c)}건 합 {e[-1]:+,.0f} 낙폭 {(np.maximum.accumulate(e)-e).max():,.0f} 해별 {f(c)}")
    # 지금 BTW·POWER
    import urllib.request as UR
    for s in ("BTWUSDT", "POWERUSDT"):
        k = json.load(UR.urlopen(f"https://fapi.binance.com/fapi/v1/klines?symbol={s}&interval=1h&limit=1500", timeout=20))[:-1]; t = np.array([int(y[0]) for y in k]); z = np.array([[float(a) for a in y[1:6]] for y in k]); T, e = env(t, z); ns = {"__builtins__": {}}
        print(s, {n: round(float(eval(q, ns, e)[-1]), 2) for n, q in {"종가": "c", "급등배수": "hi(h,120)/lo(l,180)", "고점대비%": "100*(c/hi(h,120)-1)", "고점뒤 일": "since_hi(120)/6", "저점대비%": "100*(c/lo(l,60)-1)", "저점뒤 일": "since_lo(60)/6", "밴드폭%": "bw", "4h RSI": "rsi14"}.items()}, "최근 신호", [D.fromtimestamp(int(T[j]) / 1000, Z.utc).strftime("%m-%d %H") for j in signals((T, e), rule())[0]])
