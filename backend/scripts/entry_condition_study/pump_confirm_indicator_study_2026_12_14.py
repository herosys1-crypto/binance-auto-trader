"""급등 정점 SHORT 확인 진입 + RSI·MACD·OBV·CCI 합의 (2026-12-14 사장님 「보조지표의 rsi macd obv cci 지표를 같이 활용해서 … 성공율이 90% 이상이면」). 연구 전용 · 주문 없음.
신호 뒤 120시간 안, 1시간봉 마감마다: 종가 ≤ 신호가×(1−g) 그리고 4지표 중 k개 이상 약세 → 다음 봉 시가 SHORT (손절 +25%).
약세: RSI14<50 · MACD hist<0 · OBV<OBV 20평균 · CCI20<0. 봉 = 1h / 4h(마감된 것만) / 둘 다. 고르기는 앞 18개월로만, 확인은 최근 6개월(반대로도).
"""
import itertools, math, random, statistics as Q, sys
from dataclasses import replace
import pump_confirm_entry_study_2026_12_14 as C
from pump_confirm_entry_study_2026_12_14 import S, H, X, M, DATA, IX, P0

def ema(x, n):
    a = 2 / (n + 1); o = [x[0]]
    for v in x[1:]: o.append(o[-1] + a * (v - o[-1]))
    return o
def ind(b):
    """b=[t,o,h,l,c,v] → 봉마다 (rsi, hist, obv−ma20, cci) (그 봉 마감까지만 사용)"""
    n = len(b); c = [x[4] for x in b]; m = [a - d for a, d in zip(ema(c, 12), ema(c, 26))]; sg = ema(m, 9)
    obv = [0.0]; g = l = 0.0; rsi = [None] * n
    for i in range(1, n):
        d = c[i] - c[i - 1]; obv.append(obv[-1] + (b[i][5] if d > 0 else -b[i][5] if d < 0 else 0))
        if i <= 14:
            g += max(d, 0) / 14; l += max(-d, 0) / 14
        else: g = (g * 13 + max(d, 0)) / 14; l = (l * 13 + max(-d, 0)) / 14
        if i >= 14: rsi[i] = 100 - 100 / (1 + g / l) if l else 100.0
    tp = [(x[2] + x[3] + x[4]) / 3 for x in b]; out = []
    for i in range(n):
        if i < 34: out.append(None); continue
        w = tp[i - 19:i + 1]; mu = sum(w) / 20; md = sum(abs(y - mu) for y in w) / 20
        out.append((rsi[i], m[i] - sg[i], obv[i] - sum(obv[i - 19:i + 1]) / 20, (tp[i] - mu) / (.015 * md) if md else 0.0))
    return out
def agg4(rows):
    o = {}
    for t, a, h, l, c, v in rows:
        k = t // (4 * H); z = o.get(k)
        if z is None: o[k] = [k * 4 * H, a, h, l, c, v, 1]
        else: z[2] = max(z[2], h); z[3] = min(z[3], l); z[4] = c; z[5] += v; z[6] += 1
    return [z for _, z in sorted(o.items()) if z[6] == 4]
CACHE = {}
def feats(per, s):
    if (per, s) not in CACHE:
        r = DATA[per][s]; b4 = agg4(r); CACHE[per, s] = (ind(r), {b[0] + 4 * H: z for b, z in zip(b4, ind(b4))})
    return CACHE[per, s]
bear = lambda z: None if z is None else (z[0] < 50, z[1] < 0, z[2] < 0, z[3] < 0)
def prep(sg, W=120):
    """신호마다 창 안의 (봉 위치, 하락률, 1h 약세 4칸, 4h 약세 4칸, 원값)"""
    out = []
    for per, s, en in sg:
        rows = DATA[per][s]; j = IX[per][s][en["T"]]; f1, f4 = feats(per, s); w = []
        for k in range(j - 1, min(len(rows) - 1, j + W)):           # j−1 = 신호 봉 마감 순간 → 바로 진입과 같은 자리
            te = rows[k][0] + H; w.append((k, 1 - rows[k][4] / en["e"], bear(f1[k]), bear(f4.get(te // (4 * H) * 4 * H)), f1[k]))
        out.append((per, s, en, w))
    return out
SIM = {}
def ex(per, s, q, mode):
    key = (per, s, q, mode)
    if key not in SIM:
        rows = DATA[per][s]; e = rows[q][1]
        if mode == "engine": r = S.sim(rows, q, {"side": "SHORT", "e": e, "sl": e * 1.25}, "now"); SIM[key] = (r["pnl"], r["out"], r["why"])
        else:                                                           # ("tp", 익절 가격폭, 손절 가격폭) 한 번에 전량
            _, tp, sl = mode; res = None
            for t, o, h, l, c, v in rows[q:]:
                if h >= e * (1 + sl): px = max(o, e * (1 + sl)); res = (px, t); break
                if l <= e * (1 - tp): res = (e * (1 - tp), t); break
            px, t = res or (rows[-1][4], rows[-1][0]); SIM[key] = (2000 * (1 - px / e) - 2 - 2 * px / e, t + H, "x" if res else "OPEN")
    return SIM[key]
def trades(pp, ok, mode="engine"):
    out = []
    for per, s, en, w in pp:
        k = next((x[0] for x in w if ok(x)), None)
        if k is None: continue
        p, o, why = ex(per, s, k + 1, mode); out.append({"per": per, "sym": s, "sig": en["T"], "T": DATA[per][s][k + 1][0], "p2": p, "out": o, "why": why})
    return cap(out)
def cap(v, n=3):
    act, out = [], []
    for x in sorted(v, key=lambda z: z["T"]):
        act = [a for a in act if a["out"] > x["T"]]
        if len(act) < n and all(a["sym"] != x["sym"] for a in act): act.append(x); out.append(x)
    return out
def cond(g, tf, k):
    def ok(x):
        if x[1] < g: return False
        a, b = x[2], x[3]; f = lambda z: z is not None and sum(z) >= k
        return f(a) if tf == "1h" else f(b) if tf == "4h" else f(a) and f(b)
    return ok
def row(v):
    z = {}
    for per in ("old", "new"):
        p = [x["p2"] for x in v if x["per"] == per]; z[per] = (len(p), round(sum(p)), round(100 * sum(y > 0 for y in p) / max(1, len(p))))
    p = [x["p2"] for x in v]; c = pk = dd = 0
    for x in sorted(v, key=lambda y: y["out"]): c += x["p2"]; pk = max(pk, c); dd = min(dd, c - pk)
    n = len(p); aw = Q.mean([y for y in p if y > 0] or [0]); al = -Q.mean([y for y in p if y <= 0] or [0])
    return dict(n=n, sum=round(sum(p)), win=round(100 * sum(y > 0 for y in p) / max(1, n), 1), need=round(100 * al / (al + aw), 1) if al + aw else 0, dd=round(dd), big=sum(y <= -400 for y in p), **z)
def show(nm, v):
    r = row(v); print(f"{nm:26s} n{r['n']:4d} 합{r['sum']:+6d} 승{r['win']:5.1f}% (본전 {r['need']:4.1f}%) 큰손실{r['big']:3d} 낙폭{r['dd']:+6d} | 앞 {r['old'][0]:3d}건 {r['old'][1]:+6d} 승{r['old'][2]}% · 최근 {r['new'][0]:3d}건 {r['new'][1]:+6d} 승{r['new'][2]}%"); return r
if __name__ == "__main__":
    b4, bx = prep(C.sigs(P0)), prep(C.sigs(replace(P0, rise48=1.5, rsi=75.0)))
    G = [(g, tf, k) for g in (-9, 0., .03, .05, .10) for tf in ("1h", "4h", "둘다") for k in (2, 3, 4)]
    for nm, pp in (("4H", b4), ("4H 완화", bx)):
        print(f"\n## {nm} 신호 {len(pp)} · 실주문 청산"); show("바로", trades(pp, lambda x: True))
        for g in (.03, .05, .10): show(f"-{g*100:.0f}% 만", trades(pp, lambda x: x[1] >= g))
        for g, tf, k in G: show(f"{'가격무관' if g<0 else f'-{g*100:.0f}%'} {tf} {k}/4", trades(pp, cond(g, tf, k)))
    print("\n## 지표 하나씩 (4H, −3% 와 함께)")
    for tf, c in (("1h", 2), ("4h", 3)):
        for i, n in enumerate(("RSI", "MACD", "OBV", "CCI")): show(f"-3% {tf} {n}", trades(b4, lambda x: x[1] >= .03 and x[c] is not None and x[c][i]))
    print("\n## 승률 90% 만들기 — 익절·손절 폭을 바꾸면 (가격 기준, 전량 한 번)")
    for nm, ok in (("바로", lambda x: True), ("-3%", cond(.03, "1h", 0)), ("-3% 둘다4/4", cond(.03, "둘다", 4)), ("-10%", cond(.10, "1h", 0)), ("-10% 둘다4/4", cond(.10, "둘다", 4))):
        for tp, sl in itertools.product((.03, .05, .08, .125), (.15, .25, .40)): show(f"{nm} 익절{tp*100:.1f} 손절{sl*100:.0f}", trades(b4, ok, ("tp", tp, sl)))
    print("\n## 한쪽에서 고르고 다른 쪽에서 확인 (4H · 실주문 청산 45칸)")
    for a, b in (("old", "new"), ("new", "old")):
        R = [(x, row(trades(b4, cond(*x)))) for x in G]; R = [r for r in R if r[1][a][0] >= 20]
        for by, f in (("승률", lambda r: (r[1][a][2], r[1][a][1])), ("합계", lambda r: r[1][a][1])):
            z = max(R, key=f); print(f"{a} {by} 1등 {z[0]} → {a} {z[1][a]} · {b} {z[1][b]}")
