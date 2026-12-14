"""pump_near_top_reentry_study 후보(거래량 폭발 감소 + 15분 약세) 흔들어 보기 — 배수·감소폭·더 오름·손절 여유 · 무작위 대비 · 548 손절 13건 한 줄씩 · POWER. 연구 전용."""
import inspect, sys
import pump_near_top_reentry_study_2026_12_14 as N
from pump_near_top_reentry_study_2026_12_14 import *
def groups():
    b4 = prep(C.sigs(P0)); bx = prep(C.sigs(replace(P0, rise48=1.5, rsi=75.0))); kk = {(p, s, e["T"]) for p, s, e, _ in b4}; only = [z for z in bx if (z[0], z[1], z[2]["T"]) not in kk]; G = {}
    for nm, pp, now in (("㉠", b4, 0), ("㉡", b4, 1), ("㉢", only, 1)):
        o = {}
        for s, q in entries(pp, okf(-9, None, 0) if now else okf(-9, "둘다", 4)):
            x = run(s, q, lev=2, sl=50.) if now else run(s, q, lev=2, add=58.); e = float(SER[s][q][1])
            if x["why"] != "손절": continue
            j = IDX[s][x["out"] - H] + 1; ref = e * 1.25 if now else (1.5 / (1 / e + .5 / (e * 1.29)) * 1.3 if x["ad"] else e * 1.3)
            if j < len(SER[s]): o.setdefault((s, j), ref)
        G[nm] = [(s, j, r) for (s, j), r in o.items()]
    return G
def vt(s, j, r, mul, cut, need15=True):
    """(i, pk, c, {조건}) — 거래량 조건만 바꿔 다시"""
    B = N.build(s, j, r); b, w = B; h1 = [b[i:i + 4] for i in range(next(i for i, x in enumerate(b) if x[0] % H == 0), len(b) - 3, 4)]
    V = [sum(x[5] for x in z) for z in h1]; at = {z[0][0] + H: n for n, z in enumerate(h1)}; o = []
    for i, pk, c, top in w:
        n = at.get(b[i][0] // H * H); ok = False
        if n is not None and n > 80: m = max(V[n - 12:n + 1]); ok = m >= mul * sum(V[n - 84:n - 12]) / 72 and V[n] <= cut * m and (not need15 or top["15분 지표 4개 약세"])
        o.append((i, pk, c, {"v": ok}))
    return b, o
if __name__ == "__main__":
    G = groups(); ln = lambda v: (lambda z: f"{z['n']:2d}건 승{z['win']:3.0f} {z['sum']:+6.0f}(앞{z['sa']:+6.0f} 최근{z['sb']:+6.0f}) 상위3뺌{sum(sorted(z['p'])[:-3]):+6.0f} 부트{boot(z['p'])[0]:+6.0f} 낙폭{z['dd']:+6.0f}")(st(cap(v, 3)))
    W = {}
    print("## 거래량 배수 × 감소폭 (㉡+㉢ = 겹치지 않는 손절 75건 / ㉠ 13건)")
    for ex, up in (("꼭대기×3", .2), ("꼭대기×3", 0.), ("꼭대기50", 0.), ("548", 0.)):
        print(f" [{ex} · +{up*100:.0f}%]")
        for mul in (0., 2., 3., 4., 6.):
            for cut in (.3, .5, .7):
                for g, J in G.items():
                    for s, j, r in J: W.setdefault((mul, cut, s, j), None) or W.__setitem__((mul, cut, s, j), vt(s, j, r, mul, cut))
                a, o = ([x for g in gs for s, j, r in G[g] for x in play(s, r, W[mul, cut, s, j], "v", up, ex)] for gs in (("㉡", "㉢"), ("㉠",)))
                print(f"   {mul:g}배·{cut*100:.0f}%↓ {ln(a)} | ㉠ {st(cap(o,3))['n']}건 {st(cap(o,3))['sum']:+.0f}")
    print("\n## 무작위로 같은 횟수(꼭대기 손절 · 최대 3번) — 우연으로 이만큼 나올 확률(㉡+㉢, +20%)")
    rnd = random.Random(3); J = [x for g in ("㉡", "㉢") for x in G[g]]; BB = {(s, j): N.build(s, j, r) for s, j, r in J}
    real = sum(x["p"] for s, j, r in J for x in play(s, r, W[4., .5, s, j], "v", .2, "꼭대기×3")); S_ = []
    for _ in range(200):
        t = 0.
        for s, j, r in J:
            b, w = BB[s, j]; ok = [z for z in w[:-8] if z[1] >= r * 1.2]; free = 0
            for _k in range(3):
                c = [z for z in ok if b[z[0]][0] >= free]
                if not c: break
                x = trade(s, b, *rnd.choice(c)[:2], "꼭대기×3")
                if not x: break
                t += x["p"]
                if x["why"] != "손절": break
                free = x["out"]
        S_.append(t)
    print(f"   실제 {real:+.0f} · 무작위 평균 {Q.mean(S_):+.0f} · 무작위가 더 나은 비율 {sum(x >= real for x in S_)/len(S_):.0%}")
    print("\n## 548 손절 13건 — 4배·50%↓·15분 약세, 더 오름 +0% / +20%")
    for s, j, r in sorted(G["㉠"], key=lambda z: SER[z[0]][z[1]][0]):
        f = lambda up, ex: " ".join(f"{x['p']:+.0f}({x['dist']:+.0%},손절{x['sl']/2:.0f}%)" for x in play(s, r, W[4., .5, s, j], "v", up, ex)) or "없음"
        print(f"  {s[:-4]:8s} {f_t(SER[s][j][0])} | +0% {f(0., '꼭대기×3')} | +20% {f(.2, '꼭대기×3')} | 548식 +0% {f(0., '548')}")
    print("\n## POWER 12/10")
    s = "POWERUSDT"; z = json.load(urllib.request.urlopen(f"https://fapi.binance.com/fapi/v1/klines?symbol={s}&interval=1h&limit=1000")); SER[s] = [[int(x[0]), *map(float, x[1:6])] for x in z][:-1]; IDX[s] = {x[0]: k for k, x in enumerate(SER[s])}
    t0 = int(D.datetime(2026, 12, 10, 9, tzinfo=D.timezone.utc).timestamp() * 1000); j = IDX[s][t0]; r = .10425
    for up in (0., .2):
        for ex in ("꼭대기×3", "548"):
            b, w = N.build(s, j, r); v = play(s, r, (b, w), "거래량 폭발 감소 + 15분 약세", up, ex); print("  ", up, ex, [(f_t(x["T"]), round(x["p"]), f"{x['dist']:+.0%}", x["why"]) for x in v])
