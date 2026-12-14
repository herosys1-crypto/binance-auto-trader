"""지표 합의 후보(−3% + 1h·4h 둘다 4/4 · 익절 가격 8% 전량 · 손절 40%) 흔들기 — 우연인지 확인. 연구 전용."""
import random
from dataclasses import replace
import pump_confirm_indicator_study_2026_12_14 as I
from pump_confirm_indicator_study_2026_12_14 import C, P0, trades, cond, show, prep, row, DATA, IX, ex, cap
sb = C.sigs(P0); sx = C.sigs(replace(P0, rise48=1.5, rsi=75.0)); key = {(s, e["T"]) for _, s, e in sb}; syb = {}
for _, s, e in sb: syb.setdefault(s, []).append(e["T"])
only = [z for z in sx if all(abs(z[2]["T"] - t) > 10 * 86_400_000 for t in syb.get(z[1], []))]
b, x, o = prep(sb), prep(sx), prep(only); M8 = ("tp", .08, .40); c0 = cond(.03, "둘다", 4)
print("## 표본"); show("4H", trades(b, c0, M8)); show("완화", trades(x, c0, M8)); show("완화에만 있는 신호", trades(o, c0, M8)); show(" 〃 지표 없이 -3%", trades(o, lambda z: z[1] >= .03, M8)); show(" 〃 바로", trades(o, lambda z: True, M8))
print("## 하락 조건·지표 개수")
for g in (-9, 0, .02, .03, .05, .08, .10):
    for k in (0, 3, 4): show(f"{g} 둘다 {k}/4", trades(b, cond(g, "둘다", k), M8))
for tf in ("1h", "4h"): show(f"-3% {tf} 4/4", trades(b, cond(.03, tf, 4), M8))
print("## 익절·손절 이웃")
for tp in (.06, .08, .10, .125):
    for sl in (.25, .30, .35, .40, .45): show(f"익절{tp*100:.1f} 손절{sl*100:.0f}", trades(b, c0, ("tp", tp, sl)))
print("## 지표 하나씩 빼기")
for i, n in enumerate(("RSI", "MACD", "OBV", "CCI")):
    f = lambda z: z is not None and all(v for q, v in enumerate(z) if q != i); show(f"{n} 빼고", trades(b, lambda z: z[1] >= .03 and f(z[2]) and f(z[3]), M8))
print("## 대조 — 지표 대신 같은 시간만큼 늦게(신호끼리 지연 시간을 섞음) · 무작위 시각")
real = trades(b, c0, M8); R = row(real); dl = []
for per, s, en, w in b:
    k = next((z[0] for z in w if c0(z)), None)
    if k is not None: dl.append(k - IX[per][s][en["T"]])
r = random.Random(5); W = []; T = []
for _ in range(400):
    v = []
    for per, s, en, w in r.sample(b, len(b)):
        if r.random() > len(dl) / len(b): continue
        j = IX[per][s][en["T"]]; k0 = j + r.choice(dl); k = next((z[0] for z in w if z[0] >= k0 and z[1] >= .03), None)     # 같은 −3% 조건은 지킨다
        if k is None: continue
        p, out, why = ex(per, s, k + 1, M8); v.append({"per": per, "sym": s, "T": DATA[per][s][k + 1][0], "p2": p, "out": out})
    z = row(cap(v)); W.append(z["win"]); T.append(z["sum"] / max(1, z["n"]))
W.sort(); T.sort(); a = R["sum"] / R["n"]
print(f"실제 승{R['win']} 건당{a:+.0f} | 지연 섞기 400회 승 중앙 {W[200]} 95% {W[380]} · 건당 중앙 {T[200]:+.0f} 95% {T[380]:+.0f} | 실제보다 나은 비율 승 {sum(q>=R['win'] for q in W)/400:.3f} 건당 {sum(q>=a for q in T)/400:.3f}")
p = [z["p2"] for z in real]; bs = sorted(sum(r.choice(p) for _ in p) for _ in range(4000)); bw = sorted(sum(r.choice(p) > 0 for _ in p) / len(p) for _ in range(4000))
print(f"부트 합 5~95% {bs[200]:+.0f}~{bs[3800]:+.0f} · 승률 5~95% {bw[200]*100:.0f}~{bw[3800]*100:.0f}%"); L = [z for z in real if z["p2"] <= 0]
print("진 거래", [(z["sym"], z["per"], round(z["p2"])) for z in L], "보유시간 중앙", sorted((z["out"] - z["T"]) / 3.6e6 for z in real)[len(real) // 2], "최장 일", max((z["out"] - z["T"]) / 8.64e7 for z in real), "확인까지 중앙 h", sorted(dl)[len(dl) // 2], "신호", len(b), "진입", len(real))
