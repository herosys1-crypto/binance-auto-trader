"""사장님 12/14 「3번 진입방식은 그대로, 익절과 손절은 1번과 같이, 진입증거금도 같은 방식」 — 재생 비교. 연구 전용(주문 없음). 증거금 1,000 · 2배 · 동시 3."""
import collections, datetime as D, random
from dataclasses import replace
import pump_confirm_indicator_study_2026_12_14 as I
from pump_confirm_indicator_study_2026_12_14 import C, P0, S, DATA, trades, cond, prep, show, cap
_ex = I.ex
def ex(per, s, q, mode):
    """("eng", 손절폭) = 1번 실주문 익절 엔진 + 손절폭만 바꿈 · 그 밖은 원래 함수."""
    if not (isinstance(mode, tuple) and mode[0] == "eng"): return _ex(per, s, q, mode)
    rows = DATA[per][s]; e = rows[q][1]; r = S.sim(rows, q, {"side": "SHORT", "e": e, "sl": e * (1 + mode[1])}, "now"); return r["pnl"], r["out"], r["why"]
I.ex = ex
OK = cond(.03, "둘다", 4)
def boot(p, f=sum, n=5000):
    r = random.Random(7); b = sorted(f([r.choice(p) for _ in p]) for _ in range(n)); return round(b[n // 20]), round(b[-n // 20])
if __name__ == "__main__":
    b4 = prep(C.sigs(P0)); bx = prep(C.sigs(replace(P0, rise48=1.5, rsi=75.0))); keys = {(p, s, en["T"]) for p, s, en, _ in b4}
    only = [z for z in bx if (z[0], z[1], z[2]["T"]) not in keys]
    print("자료 끝", {p: D.datetime.fromtimestamp(max(r[-1][0] for r in d.values()) / 1000, D.UTC).isoformat()[:16] for p, d in DATA.items()})
    V = [("1번 바로+1번청산", lambda x: True, "engine"), ("3번 지금(8%전량/40%)", OK, ("tp", .08, .40)), ("3번진입+1번청산", OK, "engine"),
         ("3번진입+8%전량/25%", OK, ("tp", .08, .25)), ("3번진입+1번익절/40%", OK, ("eng", .40))]
    R = {}
    for t, pp in (("4H", b4), ("완화에만 있는 신호(표본 밖)", only)):
        print("\n##", t)
        for nm, ok, m in V: v = trades(pp, ok, m); show(nm, v); R[t, nm] = v
    for nm, _, _ in V:
        v = R["4H", nm]; p = [z["p2"] for z in v]; w = [x for x in p if x > 0]; l = [x for x in p if x <= 0]; s = sorted(p, reverse=True); st = m = 0
        for z in sorted(v, key=lambda z: z["out"]): st = st + 1 if z["p2"] <= 0 else 0; m = max(m, st)
        hold = sorted((z["out"] - z["T"]) / 3.6e6 for z in v); mo = collections.defaultdict(float)
        for z in v: mo[D.datetime.fromtimestamp(z["T"] / 1000, D.UTC).strftime("%y%m")] += z["p2"]
        print(f"{nm:22s} 이익평균 {sum(w)/len(w):+.0f} 손실평균 {sum(l)/max(1,len(l)):+.0f} 최악 {min(p):+.0f} 최고 {max(p):+.0f} 합 5~95% {boot(p)} 상위5 빼면 {sum(s[5:]):+.0f} 연속손실 {m} 보유중앙 {hold[len(hold)//2]:.0f}h 최장 {hold[-1]/24:.0f}일 손실달 {sum(x<0 for x in mo.values())}/{len(mo)} 열림 {sum(z['why']=='OPEN' for z in v)}")
    a = {(z["sym"], z["sig"]): z["p2"] for z in R["4H", "3번 지금(8%전량/40%)"]}; b = {(z["sym"], z["sig"]): z["p2"] for z in R["4H", "3번진입+1번청산"]}; k = a.keys() & b.keys(); d = [b[x] - a[x] for x in k]
    print(f"\n짝 {len(k)}건: 1번청산 − 지금 합 {sum(d):+.0f} 5~95% {boot(d)} · 지금 이익→손실로 {sum(a[x]>0>=b[x] for x in k)} · 지금 손실→이익으로 {sum(a[x]<=0<b[x] for x in k)} · 둘 다 손실 {sum(a[x]<=0 and b[x]<=0 for x in k)} (그 합 지금 {sum(a[x] for x in k if a[x]<=0 and b[x]<=0):+.0f} / 1번 {sum(b[x] for x in k if a[x]<=0 and b[x]<=0):+.0f})")
    for x in sorted(b, key=lambda x: x[1])[-8:]: print(x[0], D.datetime.fromtimestamp(x[1] / 1000, D.UTC).strftime("%m-%d %H"), "지금", round(a.get(x, 0)), "1번청산", round(b[x]))
