"""Fix 498(급등 정점)·548(1번·3번: 보조지표 8개 약세 · 2배 · 확장 · 사다리) 규칙을 값 그대로 두고, 만들 때 안 쓴 자료(2023-01~2024-12-13 · 상장폐지 종목)에 넣는다. 연구 전용(주문 없음)."""
import os, pickle, random, sys, numpy as np
import pump_extend_500_study_2026_12_14 as E5
from pump_extend_500_study_2026_12_14 import *
import no_stop_1x_study_2026_12_14 as N1, pump_confirm_indicator_study_2026_12_14 as CI
from datetime import datetime as D, timezone as Z
SEEN = {p: set(d) for p, d in DATA.items()}; LO = {s: min(int(d[s][0][0]) for d in DATA.values() if d.get(s)) for s in set().union(*SEEN.values()) if any(d.get(s) for d in DATA.values())}
ms = lambda *a: int(D(*a, tzinfo=Z.utc).timestamp() * 1000)
def inject():
    U = pickle.load(open(os.environ["TEMP"] + "/surgeU.pkl", "rb")); U = {k: z[:2] for k, z in U.items()}; SEG = {}
    for s, (t, v) in U.items():
        a = int(np.argmax(t % (4 * H) == 0)); c = v[a + 3::4, 3]; i = np.where(c[12:] / c[:-12] >= 1.5)[0] + 12
        if not len(i): continue
        p = a + i * 4; w = []
        for x in p:
            lo, hi = max(a, int(x) - 24 * 60), min(len(t), int(x) + 24 * 80)
            lo = a + (lo - a) // 4 * 4
            if w and lo <= w[-1][1]: w[-1][1] = hi
            else: w.append([lo, hi])
        for lo, hi in w:
            if hi - lo > 24 * 10: SEG[f"{s.split('#')[0]}@{t[lo]}"] = [[int(t[k]), *map(float, v[k])] for k in range(lo, hi)]
    def put(d, n): d.clear(); d.update(n)
    put(DATA, {"u": SEG}); put(C.IX, {"u": {s: {r[0]: k for k, r in enumerate(v)} for s, v in SEG.items()}}); put(C.BARS, {"u": {s: C.PF.indicators(C.M.agg(v, 4, 0)) for s, v in SEG.items()}}); put(N1.SER, SEG); put(N1.POS, C.IX["u"]); put(PER, {s: [("u", v[0][0], v[-1][0])] for s, v in SEG.items()}); CI.CACHE.clear(); return U
def grp(s, T):
    s = s.split("@")[0]
    return "안 본 시기 2023" if T < ms(2024, 1, 1) else "안 본 시기 2024" if T < ms(2024, 12, 14) else "만들 때 쓴 시기·종목" if s in LO and T >= LO[s] else "쓴 시기·안 본 종목(상폐 등)"
G = ("안 본 시기 2023", "안 본 시기 2024", "쓴 시기·안 본 종목(상폐 등)", "만들 때 쓴 시기·종목")
def tell(nm, v):
    print(f"\n## {nm}")
    for g in ("전체", "안 본 것 모두") + G:
        z = [x for x in v if g == "전체" or (g == "안 본 것 모두" and grp(x["sym"], x["T"]) != G[3]) or grp(x["sym"], x["T"]) == g]; p = [x["p"] for x in z]
        if not p: print(f"  {g}: 0건"); continue
        w = [x for x in p if x > 0]; l = [-x for x in p if x <= 0]; c = pk = dd = 0
        for x in sorted(z, key=lambda y: y["out"]): c += x["p"]; pk = max(pk, c); dd = min(dd, c - pk)
        al, aw = np.mean(l or [0]), np.mean(w or [0]); lo, hi = boot(p); print(f"  {g}: {len(p)}건 승{100*len(w)/len(p):.1f}% (본전 {100*al/max(al+aw,1e-9):.0f}%) 합{sum(p):+,.0f} 건당{np.mean(p):+.1f} 최악{min(p):+.0f} 낙폭{dd:+,.0f} · 다시뽑기90% 합[{lo:+,.0f},{hi:+,.0f}]", flush=True)
if __name__ == "__main__":
    U = inject(); print("구간", len(DATA["u"]), "종목", len({s.split("@")[0] for s in DATA["u"]})); b4 = prep(C.sigs(P0)); bx = prep(C.sigs(replace(P0, rise48=1.5, rsi=75.0))); print("급등 정점 신호", len(b4), "완화", len(bx))
    B = [(s, POS[s][en["T"]]) for _, s, en, _ in b4]; E1, E3 = entries(b4, okf(-9, "둘다", 4)), entries(b4, okf(.03, "둘다", 4)); X1 = entries(bx, okf(-9, "둘다", 4)); kw = dict(lev=2, add=58., amt=500., mode="A", sl=60.)
    for n, e in (("1번(지표 8개 약세) · 지금 실주문 방식", E1), ("3번(−3% + 지표 8개) · 지금 실주문 방식", E3), ("지표 확인 없이 정점 신호에 바로 · 같은 청산", B), ("1번, 급등 조건을 1.5배로 넓힘", X1)): tell(n, go(e, 3, **kw))
    for n, e in (("1번 · 1배 익절 12.5%/손절 60%", E1), ("3번 · 1배 익절 12.5%/손절 60%", E3), ("바로 · 1배 익절 12.5%/손절 60%", B)): tell(n, go(e, 3, lev=1, tp=12.5, sl=60.))
    # 같은 시각 아무 코인 SHORT · 같은 청산
    R = random.Random(5); ks = [k for k in U]; o = {}
    for s, q in E1:
        T = SER[s][q][0]
        for _ in range(60):
            k = R.choice(ks); t, v = U[k]; i = int((T - t[0]) // H)
            if 720 <= i < len(t) - 24:
                nm = f"{k.split('#')[0]}@r{len(o)}"; N1.SER[nm] = [[int(t[z]), *map(float, v[z])] for z in range(i, min(len(t), i + 24 * 62))]; PER[nm] = []; o[nm] = 0
                if len(o) % 5 == 0: break
    tell("대조: 같은 시각 아무 코인 SHORT · 지금 실주문 청산(동시 제한 없음)", [{**E5.run(n, 0, **kw), "sym": n} for n in o]); pickle.dump((E1, E3), open(os.environ["TEMP"] + "/e548.pkl", "wb"))
