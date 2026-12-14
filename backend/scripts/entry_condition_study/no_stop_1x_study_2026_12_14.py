"""사장님 12/14 「레버리지를 사용하지 않고 숏으로 진입하고 손절을 하지 않은 방식」+「롱도 같이 봐줘 그리고 펀딩비를 고려에서 빼줘」.
연구 전용(주문 없음). 1배 · 손절 없음 · 한 건 1,000 USDT · 왕복 수수료 0.2%. 펀딩비 제외(사장님).
1배 격리 SHORT 청산 = 가격 +95%(유지증거금 2.5% 가정) → −1,000. 예비 증거금 k배면 +(k−0.05)·100%. LONG 1배는 청산 없음(0 이 되면 −1,000)."""
import bisect, collections, datetime as D, glob, json, os, random, sys
from dataclasses import replace
import pump_confirm_indicator_study_2026_12_14 as I
from pump_confirm_indicator_study_2026_12_14 import C, P0, DATA, H, cond, prep
A, PF = C.A, C.PF; DAY = 24 * H; f = lambda t: D.datetime.fromtimestamp(t / 1000, D.UTC)
SER = {s: DATA["old"].get(s, []) + DATA["new"].get(s, []) for s in set(DATA["old"]) | set(DATA["new"])}
POS = {s: {r[0]: i for i, r in enumerate(v)} for s, v in SER.items()}
def sim(rows, q, side, tp, liq=.95, tmax=None, bar=H):
    """tp = 가격폭. 같은 봉이면 청산이 먼저. 남으면 마지막 종가로 평가(OPEN)."""
    e = float(rows[q][1]); sg = -1 if side == "SHORT" else 1; mae = 0.0; T = rows[q][0]
    for r in rows[q:]:
        t, o, h, l, c = int(r[0]), *map(float, r[1:5]); bad = (h / e - 1) if sg < 0 else (1 - l / e); mae = max(mae, bad)
        if sg < 0 and bad >= liq: return dict(p=-1000 * max(1, liq + .05), why="청산", T=T, out=t + bar, mae=mae)
        if (l <= e * (1 - tp)) if sg < 0 else (h >= e * (1 + tp)): return dict(p=1000 * tp - 2, why="익절", T=T, out=t + bar, mae=mae)
        if tmax and t + bar - T >= tmax: return dict(p=1000 * sg * (c / e - 1) - 2, why="기간", T=T, out=t + bar, mae=mae)
    return dict(p=1000 * sg * (c / e - 1) - 2, why="OPEN", T=T, out=t + bar, mae=mae)
def cap(v, n):
    act, out = [], []
    for x in sorted(v, key=lambda z: z["T"]):
        act = [a for a in act if a["out"] > x["T"]]
        if len(act) < n and all(a["sym"] != x["sym"] for a in act): act.append(x); out.append(x)
    return out
def line(nm, v):
    if not v: print(nm, "없음"); return
    p = [x["p"] for x in v]; n = len(v); hd = sorted((x["out"] - x["T"]) / DAY for x in v); ma = sorted(x["mae"] for x in v); c = collections.Counter(x["why"] for x in v)
    cut = f(1780704000000); a = sum(x["p"] for x in v if f(x["T"]) < cut); ev = sorted([(x["T"], 1) for x in v] + [(x["out"], -1) for x in v]); m = k = 0
    for _, z in ev: k += z; m = max(m, k)
    print(f"{nm:34s} n{n:4d} 이익 {100*sum(x>0 for x in p)/n:5.1f}% 합{sum(p):+7.0f} 건당{sum(p)/n:+6.1f} 앞{a:+6.0f} 뒤{sum(p)-a:+6.0f} 최악{min(p):+6.0f} 청산{c['청산']:3d} 열림{c['OPEN']:3d}({sum(x['p'] for x in v if x['why']=='OPEN'):+.0f}) 보유일 중앙{hd[n//2]:5.1f} 90%{hd[int(n*.9)]:5.0f} 최장{hd[-1]:4.0f} 역행 중앙{100*ma[n//2]:3.0f}% 90%{100*ma[int(n*.9)]:4.0f}% 동시최대{m}")
def entries(pp, ok):
    out = []
    for per, s, en, w in pp:
        k = next((x[0] for x in w if ok(x)), None)
        if k is not None: t = DATA[per][s][k + 1][0]; out.append((s, POS[s][t]))
    return out
def go(nm, E, side, n=3, **kw): line(nm, cap([{**sim(SER[s], q, side, **kw), "sym": s} for s, q in E], n))
def longs():
    """LONG 후보: 돌파(1번 전략의 LONG) · 급등 신호 뒤 −30/−50% · 4H 급락 뒤 첫 양봉."""
    br, d3, d5, cr = [], [], [], []
    for per, d in DATA.items():
        for s in d:
            b = C.BARS[per][s]; pk = [PF.is_peak_signal(b, i, P0) for i in range(len(b))]
            for en in A.entries(s, b, pk, P0, False):
                if en["T"] not in POS[s]: continue
                q = POS[s][en["T"]]
                if en["side"] == "LONG": br.append((s, q)); continue
                r = SER[s]
                for g, o in ((.30, d3), (.50, d5)):
                    k = next((k for k in range(q, min(len(r) - 1, q + 720)) if r[k][4] <= en["e"] * (1 - g)), None)
                    if k is not None: o.append((s, k + 1))
            last = -99
            for i in range(43, len(b) - 1):
                x, y = b[i], b[i - 1]
                if i - last > 42 and min(z["c"] for z in b[i-3:i]) <= .65 * max(z["h"] for z in b[i-12:i-2]) and min((z["rsi6"] or 50) for z in b[i-3:i]) <= 20 and x["c"] > x["o"] and x["c"] > y["c"] and not PF.gap_in(b, i - 42, i, .5):
                    t = x["t"] + 4 * H
                    if t in POS[s]: cr.append((s, POS[s][t])); last = i
    return {"LONG 돌파": br, "LONG 급등뒤 −30%": d3, "LONG 급등뒤 −50%": d5, "LONG 4H급락 첫 양봉": cr}
def rnd(E, k=4):
    r = random.Random(5); out = []
    for s, q in E * k:
        n = len(SER[s])
        if n > 900: out.append((s, r.randrange(200, n - 400)))
    return out
if __name__ == "__main__":
    b4 = prep(C.sigs(P0)); bx = prep(C.sigs(replace(P0, rise48=1.5, rsi=75.0)))
    SH = {"SHORT 바로": entries(b4, lambda x: True), "SHORT 지표합의": entries(b4, cond(.03, "둘다", 4)), "SHORT −10%확인": entries(b4, lambda x: x[1] >= .10), "SHORT 완화 지표합의": entries(bx, cond(.03, "둘다", 4))}
    LG = longs()
    for side, G in (("SHORT", SH), ("LONG", LG)):
        for nm, E in G.items():
            print(f"\n## {nm} 신호 {len(E)} (1배·손절 없음·동시 3)")
            for tp in (.08, .125, .20, .30, .50): go(f"익절 {tp*100:.1f}%", E, side, tp=tp)
            for tm in (14, 30, 60): go(f"익절 20% · {tm}일 청산", E, side, tp=.20, tmax=tm * DAY)
            if side == "SHORT":
                for k in (2, 3): go(f"익절 20% · 증거금 {k}배", E, side, tp=.20, liq=k - .05)
            go("익절 20% 동시 10", E, side, n=10, tp=.20); go("대조: 같은 종목 무작위 시각 20%", rnd(E), side, n=999, tp=.20)
