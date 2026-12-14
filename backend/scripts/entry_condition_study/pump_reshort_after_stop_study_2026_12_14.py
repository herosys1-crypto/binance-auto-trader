"""사장님 12/14 「이런 경우 숏으로 진입할 방법을 찾아서 전략을 만들자고 했는데 … 우리가 실패하고 크게 수익을 볼 수 있는 자리인데 익절도 tp1 +25%가 아닌 +50%이든」.
연구 전용(주문 없음). 1번·3번(2배·확장, Fix 548)이 손절된 뒤 다시 SHORT 하는 자리 × 큰 익절. 24개월 · 왕복 0.2% · 펀딩비 제외 · ROI 는 증거금 대비.
표본 ① 손절뒤 = 1번 방식이 손절된 봉 다음부터 240시간  ② 급등뒤(표본 늘리기) = 정점 신호(4H·완화) 뒤 240시간 안에 신호가보다 +30% 넘게 오른 첫 봉 다음부터 240시간
진입: 새로 약세(손절/급등 봉 뒤 지표 8개가 한 번이라도 모두 약세가 아니었다가 다시 모두 약세) · 그 뒤 꼭대기에서 0·10·20% 이상 내려온 종가 · 대조 = 바로
청산(2배, 확장 없음): 사다리 25 시작(지금) · 사다리 50 시작 · 전량 50 · 전량 80 · 손절 −60 / −30
통과 기준(결과 보기 전에 정함 · Claude가 정함): ① 표본 n ≥ 25 이고 합 + · 앞 18개월·최근 6개월 둘 다 + · 상위 3건 빼도 + · 부트 5% ≥ 0 · ② 표본에서도 합 + 이고 두 기간 +.
"""
from dataclasses import replace
from pump_extend_500_study_2026_12_14 import *
LAD = CF.TP_LADDER
EXITS = {"사다리25": ("lad", LAD), "사다리50": ("lad", tuple(x + 25 for x in LAD)), "전량50": (50., LAD), "전량80": (80., LAD)}
def sim(s, q, ex, sl, **kw):
    tp, lad = EXITS[ex]; CF.TP_LADDER = lad
    try: return {**run(s, q, lev=2, tp=tp, sl=sl, **kw), "sym": s}
    finally: CF.TP_LADDER = LAD
IDX = {s: {int(r[0]): k for k, r in enumerate(v)} for s, v in SER.items()}
def again(s, j, drop, W=240):
    """j = 손절·급등 봉 다음 위치. 마감된 봉만 보고 다음 봉 시가에 진입할 위치."""
    rows = SER[s]; pk = max(float(r[2]) for r in rows[max(0, j - 1):j]) if j else 0; fresh = False
    if drop is None: return j if j < len(rows) else None
    for k in range(j, min(len(rows) - 1, j + W)):
        pk = max(pk, float(rows[k][2])); a, b = nbear(s, int(rows[k][0]) + H); all8 = a + b == 8
        if not all8: fresh = True
        elif fresh and float(rows[k][4]) <= pk * (1 - drop): return k + 1
    return None
def uniq(v):
    o = {}
    for s, q in v: o.setdefault((s, q), 1)
    return sorted(o, key=lambda z: SER[z[0]][z[1]][0])
def rep(nm, v):
    z = st(cap(v, 3)); p = sorted(z["p"])
    print(f"  {nm:26s} {z['n']:3d}건 승{z['win']:5.1f}(본전{z['be']:4.1f}) 합{z['sum']:+6.0f} 앞{z['na']:3d}건{z['sa']:+6.0f} 최근{z['nb']:3d}건{z['sb']:+6.0f} 최악{z['worst']:+5.0f} 낙폭{z['dd']:+6.0f} 상위3뺌{sum(p[:-3]):+6.0f} 부트5%{boot(z['p'])[0] if p else 0:+6.0f}", flush=True)
    return z
if __name__ == "__main__":
    b4 = prep(C.sigs(P0)); bx = prep(C.sigs(replace(P0, rise48=1.5, rsi=75.0)))
    stops = {}
    for nm, pp, g in (("1번", b4, -9), ("3번", b4, .03), ("완화", bx, -9)):
        E = entries(pp, okf(g, "둘다", 4)); T = [(s, q, run(s, q, lev=2, add=58.)) for s, q in E]; L = [x for x in T if x[2]["why"] == "손절"]
        stops[nm] = uniq([(s, IDX[s][x["out"] - H] + 1) for s, q, x in L if IDX[s][x["out"] - H] + 1 < len(SER[s])])
        print(f"{nm}: 거래 {len(T)} 손절 {len(L)}")
    print("\n손절 뒤 240시간 안에 손절가보다 얼마나 내려갔나(최저 저가)")
    for nm in ("1번", "완화"):
        d = sorted(1 - min(float(r[3]) for r in SER[s][j:j + 240]) / float(SER[s][j][1]) for s, j in stops[nm]); u = sorted(max(float(r[2]) for r in SER[s][j:j + 240]) / float(SER[s][j][1]) - 1 for s, j in stops[nm])
        print(f"  {nm} {len(d)}건 내림 중앙 {d[len(d)//2]*100:.0f}% · 25%↑ {sum(x>=.25 for x in d)}건 · 40%↑ {sum(x>=.4 for x in d)}건 | 더 오름 중앙 {u[len(u)//2]*100:.0f}% · 30%↑ {sum(x>=.3 for x in u)}건")
    ev = []
    for pp in (b4, bx):
        for per, s, en, w in pp:
            if en["T"] not in IDX[s]: continue
            a = IDX[s][en["T"]]; k = next((k for k in range(a, min(len(SER[s]), a + 240)) if float(SER[s][k][2]) >= en["e"] * 1.3), None)
            if k is not None and k + 1 < len(SER[s]): ev.append((s, k + 1))
    ev = uniq(ev); groups = {"① 1번 손절뒤": stops["1번"], "① 완화 손절뒤": stops["완화"], "② 급등뒤(+30%)": ev}
    R = {}
    for gn, J in groups.items():
        print(f"\n##### {gn} 사건 {len(J)}")
        for dn, d in (("바로(대조)", None), ("새로 약세", 0.), ("새로 약세·꼭대기−10%", .1), ("새로 약세·꼭대기−20%", .2)):
            E = uniq([(s, q) for s, q in ((s, again(s, j, d)) for s, j in J) if q is not None]); print(f" [{dn}] 진입 {len(E)}")
            for ex in EXITS:
                for sl in (60., 30.): R[gn, dn, ex, sl] = rep(f"{ex} 손절{sl:.0f}", [sim(s, q, ex, sl) for s, q in E])
    ok = lambda z, n: z["n"] >= n and z["sum"] > 0 and z["sa"] > 0 and z["sb"] > 0
    print("\n## 통과"); c = 0
    for (g, d, ex, sl), z in R.items():
        if g.startswith("① 완화") and ok(z, 25) and sum(sorted(z["p"])[:-3]) > 0 and boot(z["p"])[0] >= 0 and ok(R["② 급등뒤(+30%)", d, ex, sl], 1): c += 1; print(" ★", d, ex, sl)
    print("통과", c)
    print("\n## 1번 자체의 익절만 키우면 (2배·확장 −58·손절 −60)")
    for nm, g in (("1번", -9), ("3번", .03)):
        E = entries(b4, okf(g, "둘다", 4))
        for ex in EXITS: rep(f"{nm} {ex}", [sim(s, q, ex, 60., add=58.) for s, q in E])
    print("\n## POWER 12/10 손절 뒤")
    for s, j in stops["1번"]:
        if s == "POWERUSDT":
            import datetime as D
            for d in (None, 0., .1, .2):
                q = again(s, j, d)
                if q: print("  ", d, D.datetime.fromtimestamp(SER[s][q][0] / 1000, D.timezone.utc), SER[s][q][1], {e: round(sim(s, q, e, 60.)["p"]) for e in EXITS})
