"""사장님 12/14 「손절청산후 50% 더오른 종목에 다시 포지션 진입」 — 손절가보다 X% 더 오르면 다시 SHORT (연구 전용 · 주문 없음 · 판정 무변경).
손절 뒤 240시간 안. 진입 = ㉮ 그 가격에 닿은 봉의 다음 봉 시가 · ㉯ 닿은 뒤 지표 8개가 모두 약세가 된 다음 봉 시가. 통과 기준은 pump_reshort_after_stop_study 와 같다(n≥25·두 기간 +·상위3 빼도 +·부트5%≥0).
표본 = 1번 손절 · 완화(4hx 조건) 손절 · 비교용 급등(신호가보다 +30% 된 첫 봉 = 손절 근처).
"""
from pump_reshort_after_stop_study_2026_12_14 import *
def up(s, j, ref, x, ind, W=240):
    rows = SER[s]; hit = False
    for k in range(j, min(len(rows) - 1, j + W)):
        hit = hit or float(rows[k][2]) >= ref * (1 + x)
        if hit and (not ind or sum(nbear(s, int(rows[k][0]) + H)) == 8): return k + 1
    return None
if __name__ == "__main__":
    b4 = prep(C.sigs(P0)); bx = prep(C.sigs(replace(P0, rise48=1.5, rsi=75.0))); G = {}
    for nm, pp in (("1번 손절뒤", b4), ("완화 손절뒤", bx)):
        o = {}
        for s, q in entries(pp, okf(-9, "둘다", 4)):
            x = run(s, q, lev=2, add=58.)
            if x["why"] == "손절":
                e = float(SER[s][q][1]); a = e * 1.29; j = IDX[s][x["out"] - H] + 1; ref = 1.5 / (1 / e + .5 / a) * 1.3
                if j < len(SER[s]): o.setdefault((s, j), ref)
        G[nm] = [(s, j, r) for (s, j), r in o.items()]
    o = {}
    for pp in (b4, bx):
        for per, s, en, w in pp:
            if en["T"] not in IDX[s]: continue
            a = IDX[s][en["T"]]; k = next((k for k in range(a, min(len(SER[s]), a + 240)) if float(SER[s][k][2]) >= en["e"] * 1.3), None)
            if k is not None and k + 1 < len(SER[s]): o.setdefault((s, k + 1), en["e"] * 1.3)
    G["급등(+30%)뒤"] = [(s, j, r) for (s, j), r in o.items()]
    for g, J in G.items():
        print(f"\n##### {g} {len(J)}건")
        for x in (.2, .3, .5, .7, 1.0):
            for ind in (False, True):
                E = uniq([(s, q) for s, q in ((s, up(s, j, r, x, ind)) for s, j, r in J) if q]); print(f" [+{x*100:.0f}% {'+지표8약세' if ind else '바로'}] 진입 {len(E)}")
                if not E: continue
                for ex in ("사다리25", "사다리50", "전량50"): rep(f"{ex} 손절60", [sim(s, q, ex, 60.) for s, q in E])
                if x == .5 and g == "1번 손절뒤" and not ind:
                    import datetime as D
                    for s, q in E: z = sim(s, q, "사다리50", 60.); print("     ", s, D.datetime.fromtimestamp(SER[s][q][0] / 1000, D.timezone.utc).strftime("%y-%m-%d"), f"{z['p']:+.0f}", z["why"])
