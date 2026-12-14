"""no_stop_1x_study 의 가장 나은 칸(지표 합의 · 1배 · 익절 12.5% 부근) 점검 — 손절 있음/없음 · 이웃 값 · 부트스트랩 · 표본 밖. 연구 전용."""
import random
from no_stop_1x_study_2026_12_14 import *
def stop(E, tp, sl, n=3):
    v = []
    for s, q in E:
        x = sim(SER[s], q, "SHORT", tp, liq=sl)
        if x["why"] == "청산": x["p"] = -1000 if sl >= .95 else -1000 * sl - 2
        v.append({**x, "sym": s})
    return cap(v, n)
if __name__ == "__main__":
    b4 = prep(C.sigs(P0)); bx = prep(C.sigs(replace(P0, rise48=1.5, rsi=75.0))); ok = cond(.03, "둘다", 4); kk = {(p, s, e["T"]) for p, s, e, _ in b4}
    G = {"4H": entries(b4, ok), "완화에만(표본 밖)": entries([z for z in bx if (z[0], z[1], z[2]["T"]) not in kk], ok)}
    for nm, E in G.items():
        print("\n##", nm)
        for tp in (.10, .125, .15): 
            for sl in (.25, .40, .60, .95): line(f"익절 {tp*100:.1f} {'손절 없음' if sl == .95 else f'손절 {sl*100:.0f}'}", stop(E, tp, sl))
        p = [x["p"] for x in stop(E, .125, .95)]; r = random.Random(1); b = sorted(sum(r.choice(p) for _ in p) for _ in range(5000)); print("합 5~95%", round(b[250]), round(b[4750]), "합이 음수일 비율", sum(x < 0 for x in b) / 5000)
        for x in stop(E, .125, .95):
            if x["p"] < -900: print("청산", x["sym"], f(x["T"]).date(), round((x["out"] - x["T"]) / DAY, 1), "일")
    print("\n## 강제청산 직전 +90% 에서 먼저 닫기 (Fix 546 설계 값)")
    for nm, E in G.items():
        for tp in (.125,):
            v = []
            for s, q in E:
                x = sim(SER[s], q, "SHORT", tp, liq=.90, tmax=60 * DAY)
                if x["why"] == "청산": x["p"] = -902
                v.append({**x, "sym": s})
            line(f"{nm} 12.5 / +90% / 60일", cap(v, 3))
