"""사장님 12/14 「1번을 수정해줘 성공율을 높일수 있는 로직으로 개선안을 찾아줘」 — 급등 정점 4H(Fix 498·501) 진입 확인 × 지표 × 익절·손절 격자.
연구 전용(주문 없음). 돈 = 명목 1,000(1배 증거금 1,000 · 2배면 증거금 500 — 손절 40% 이하만 가능) · 동시 3 · 왕복 0.2% · 펀딩비 제외(사장님). 전량 한 번 익절.
고르는 법(먼저 정함 · Claude가 정함): ① 두 기간(앞 18개월·최근 6개월) 각각 승 ≥90% 이고 합 + ② 표본 밖(완화에만 있는 신호) 합 + · 승 ≥88% ③ 합 부트스트랩 5% ≥ 0 ④ 이웃 칸도 +. 전체 n ≥ 60.
"""
import itertools, random, sys
from no_stop_1x_study_2026_12_14 import *
CUT = 1780704000000
def S1(E, tp, sl, n=3):
    v = []
    for s, q in E:
        x = dict(sim(SER[s], q, "SHORT", tp, liq=sl, tmax=60 * DAY))
        if x["why"] == "청산":                                   # 갭이면 시가에 손절
            k = POS[s][x["out"] - H]; e = float(SER[s][q][1]); px = max(float(SER[s][k][1]), e * (1 + sl)) if k > q else e * (1 + sl)
            x["p"] = max(-1000., -1000 * (px / e - 1) - 2)
        v.append({**x, "sym": s})
    return cap(v, n)
def st(v):
    a = [x["p"] for x in v if x["T"] < CUT]; b = [x["p"] for x in v if x["T"] >= CUT]; p = a + b
    w = lambda z: 100 * sum(x > 0 for x in z) / max(1, len(z)); c = pk = dd = 0
    for x in sorted(v, key=lambda y: y["out"]): c += x["p"]; pk = max(pk, c); dd = min(dd, c - pk)
    g = [x for x in p if x > 0]; l = [-x for x in p if x <= 0]; al = sum(l) / max(1, len(l)); ag = sum(g) / max(1, len(g))
    return dict(n=len(p), win=w(p), be=100 * al / max(1e-9, al + ag), sum=sum(p), wa=w(a), sa=sum(a), na=len(a), wb=w(b), sb=sum(b), nb=len(b), worst=min(p or [0]), dd=dd, p=p)
def boot(p, n=3000):
    r = random.Random(1); b = sorted(sum(r.choice(p) for _ in p) for _ in range(n)); return b[n // 20], b[-n // 20]
def show(nm, z, o=None):
    print(f"{nm:34s} n{z['n']:4d} 승{z['win']:5.1f}(본전{z['be']:4.1f}) 합{z['sum']:+6.0f} | 앞{z['na']:4d} {z['wa']:3.0f}% {z['sa']:+6.0f} · 최근{z['nb']:3d} {z['wb']:3.0f}% {z['sb']:+6.0f} | 최악{z['worst']:+5.0f} 낙폭{z['dd']:+6.0f} 부트5%{boot(z['p'])[0]:+6.0f}" + (f" | 표본밖 {o['n']} {o['win']:.0f}% {o['sum']:+.0f}" if o else ""))
def okf(g, tf, k): return (lambda x: x[1] >= g) if not tf else cond(g, tf, k)
if __name__ == "__main__":
    b4 = prep(C.sigs(P0)); bx = prep(C.sigs(replace(P0, rise48=1.5, rsi=75.0))); kk = {(p, s, e["T"]) for p, s, e, _ in b4}
    only = [z for z in bx if (z[0], z[1], z[2]["T"]) not in kk]
    EN = [(g, tf, k) for g in (-9, .0, .03, .05, .08, .10, .12) for tf, k in ((None, 0), ("1h", 3), ("1h", 4), ("4h", 3), ("4h", 4), ("둘다", 3), ("둘다", 4))]
    EX = [(t, s) for t in (.05, .08, .10, .125, .15) for s in (.15, .25, .40, .60, .90)]
    GE = {e: (entries(b4, okf(*e)), entries(only, okf(*e))) for e in EN}; R = {}
    for e in EN:
        for x in EX: R[e, x] = (st(S1(GE[e][0], *x)), st(S1(GE[e][1], *x)))
    nm = lambda e, x: f"{'바로' if e[0] < -1 else f'-{e[0]*100:.0f}%'} {e[1] or '지표없음'}{e[2] or ''} 익{x[0]*100:g}/손{x[1]*100:.0f}"
    print(f"칸 {len(R)}\n## 지금 자리(바로 진입)에서 익절·손절만 바꾸면")
    for x in EX: show(nm((-9, None, 0), x), *R[(-9, None, 0), x])
    P = {k: v for k, v in R.items() if v[0]["n"] >= 60 and v[0]["wa"] >= 90 and v[0]["wb"] >= 90 and v[0]["sa"] > 0 and v[0]["sb"] > 0}
    Q = {k: v for k, v in P.items() if v[1]["sum"] > 0 and v[1]["win"] >= 88 and boot(v[0]["p"])[0] >= 0}
    print(f"\n## ① 통과 {len(P)}칸 · ①②③ 통과 {len(Q)}칸 (합 순)")
    for k, v in sorted(P.items(), key=lambda z: -z[1][0]["sum"])[:30]: show(("★" if k in Q else " ") + nm(*k), *v)
    print("\n## 한쪽 기간에서만 고르고(승≥90·n≥25·합 1등 5개) 다른 쪽에서 확인")
    for a, b in (("a", "b"), ("b", "a")):
        T = [(k, v[0]) for k, v in R.items() if v[0]["n" + a] >= 25 and v[0]["w" + a] >= 90 and v[0]["s" + a] > 0]
        for k, z in sorted(T, key=lambda t: -t[1]["s" + a])[:5]: print("앞→최근" if a == "a" else "최근→앞", nm(*k), f"{z['n'+a]}건 {z['w'+a]:.0f}% {z['s'+a]:+.0f} → {z['n'+b]}건 {z['w'+b]:.0f}% {z['s'+b]:+.0f}")
    L = longs()["LONG 돌파"]; print("\n## 1번의 LONG 돌파", len(L))
    def lsim(s, q, tp, sl):
        rows = SER[s]; e = float(rows[q][1]); T = rows[q][0]
        for r in rows[q:]:
            t, o, h, l, c = int(r[0]), *map(float, r[1:5])
            if l <= e * (1 - sl): return dict(p=1000 * (min(o, e * (1 - sl)) / e - 1) - 2, T=T, out=t + H, why="손절")
            if h >= e * (1 + tp): return dict(p=1000 * tp - 2, T=T, out=t + H, why="익절")
        return dict(p=1000 * (c / e - 1) - 2, T=T, out=t + H, why="OPEN")
    for t, s in itertools.product((.05, .08, .125, .20), (.10, .25, .60)): show(f"LONG 익{t*100:g}/손{s*100:.0f}", st(cap([{**lsim(a, q, t, s), "sym": a} for a, q in L], 3)))
