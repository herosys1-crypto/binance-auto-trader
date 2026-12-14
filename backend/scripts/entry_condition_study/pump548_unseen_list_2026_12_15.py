"""안 본 자료 36건을 한 건씩 + 비트코인 OBV·MACD 국면·동시 제한·확률 검사."""
from pump548_unseen_2026_12_15 import *
from math import comb
if __name__ == "__main__":
    U = inject(); b4 = prep(C.sigs(P0)); kw = dict(lev=2, add=58., amt=500., mode="A", sl=60.); from obv_macd_final_2026_12_15 import reg
    g = reg(U); DY = 86_400_000; E1 = entries(b4, okf(-9, "둘다", 4)); v = go(E1, 3, **kw); d = lambda t: D.fromtimestamp(t / 1000, Z.utc).strftime("%y-%m-%d %H")
    import json; NOW = {f[:-5] for f in os.listdir("cache_1h_all")}
    for x in sorted(v, key=lambda y: y["T"]):
        if grp(x["sym"], x["T"]) == G[3]: continue
        r = SER[x["sym"]]; q = POS[x["sym"]][x["T"]]; e = r[q][1]; w = r[q:q + 24 * 60]; vol = sum(z[4] * z[5] for z in r[max(0, q - 24):q]) / 1e6; gap = max(abs(b[1] / a[4] - 1) for a, b in zip(r[max(0, q - 200):q + 200], r[max(0, q - 200) + 1:q + 200]))
        print(f"{x['sym'].split('@')[0]:16s} {d(x['T'])} → {d(x['out'])} {x['why']} {x['p']:+7.0f} 확장{int(x['ad'])} | 진입 {e:.6g} 최대 +{100*(max(z[2] for z in w)/e-1):.0f}% 최저 {100*(min(z[3] for z in w)/e-1):.0f}% 24h거래 {vol:,.0f}백만 최대틈 {100*gap:.1f}% {'지금도 상장' if x['sym'].split('@')[0] in NOW else '자료에 없던 종목'} 비트 {g.get(x['T']//DY)}")
    for nm, f in (("안 본 것", lambda x: grp(x["sym"], x["T"]) != G[3]), ("쓴 것", lambda x: grp(x["sym"], x["T"]) == G[3])):
        for b, bn in ((-1, "비트 약세"), (0, "엇갈림"), (1, "비트 강세")): p = [x["p"] for x in v if f(x) and g.get(x["T"] // DY, 0) == b]; print(nm, bn, len(p), f"승{100*np.mean([y>0 for y in p]):.0f}% 합{sum(p):+,.0f}" if p else "")
    a = [x["p"] > 0 for x in v if grp(x["sym"], x["T"]) != G[3]]; n, k = len(a), sum(a); print("성공률이 정말 88.9%라면", n, "건 중", k, "건 이하로 맞힐 확률", round(sum(comb(n, i) * .889 ** i * .111 ** (n - i) for i in range(k + 1)), 4))
    yy = {}
    for x in v: yy.setdefault(D.fromtimestamp(x["T"] / 1000, Z.utc).strftime("%y") + ("상" if int(D.fromtimestamp(x["T"] / 1000, Z.utc).strftime("%m")) < 7 else "하"), []).append(x["p"])
    print("전체 반기별", {k: (len(p), f"{100*np.mean([y>0 for y in p]):.0f}%", round(sum(p))) for k, p in sorted(yy.items())})
