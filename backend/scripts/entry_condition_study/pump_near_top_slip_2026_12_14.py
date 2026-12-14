"""반박 심사 반영 — 후보(4배·절반·15분 약세·+20%·꼭대기+3%·최대 3번)를 손절 사건 단위 부트스트랩 + 진입·청산 미끄러짐 0.5/1%(가격)로. 연구 전용."""
from pump_near_top_check_2026_12_14 import *
G = groups(); ev = {g: [(SER[s][j][0], [x["p"] for x in play(s, r, vt(s, j, r, 4., .5), "v", .2, "꼭대기×3")]) for s, j, r in J] for g, J in G.items()}
for nm, gs in (("㉡+㉢", "㉡㉢"), ("㉠", "㉠")):
    E = [x for g in gs for x in ev[g] if x[1]]
    for sp in (0., .005, .01):
        p = [(t, sum(v) - len(v) * 2 * 2000 * sp) for t, v in E]; a = [x for t, x in p if t < CUT]; b = [x for t, x in p if t >= CUT]; z = a + b
        print(nm, f"미끄러짐 {sp:.1%} 사건 {len(z)} 거래 {sum(len(v) for _, v in E)} 이긴 사건 {sum(x>0 for x in z)/len(z):.0%} 합 {sum(z):+.0f} 앞 {sum(a):+.0f} 최근 {sum(b):+.0f} 사건 부트5% {boot(z)[0]:+.0f}")
