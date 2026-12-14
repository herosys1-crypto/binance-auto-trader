"""pump_4h_winrate_study 의 1등(신호 뒤 지표 8개 모두 약세가 되는 첫 순간 · 가격 조건 없음) 깨 보기 — 3번과 겹침 · 이웃 · 창 · 대조 · 분기 · 실행 지연. 연구 전용."""
import collections, random
from pump_4h_winrate_study_2026_12_14 import *
if __name__ == "__main__":
    S0 = C.sigs(P0); b4 = prep(S0); bx = prep(C.sigs(replace(P0, rise48=1.5, rsi=75.0))); kk = {(p, s, e["T"]) for p, s, e, _ in b4}
    only = [z for z in bx if (z[0], z[1], z[2]["T"]) not in kk]; A, B = okf(-9, "둘다", 4), okf(.03, "둘다", 4)
    print("## 이웃(익절·손절) — 지표 8개 약세, 가격 무관")
    for t in (.08, .09, .10, .11, .125, .14, .15):
        for s in (.40, .50, .60, .70, .80, .90): show(f"익{t*100:g}/손{s*100:.0f}", st(S1(entries(b4, A), t, s)), st(S1(entries(only, A), t, s)))
    print("\n## 기다리는 창"); 
    for W in (12, 24, 48, 72, 120, 240):
        w = prep(S0, W)
        for x in ((.125, .60), (.125, .90)): show(f"{W}h 익{x[0]*100:g}/손{x[1]*100:.0f}", st(S1(entries(w, A), *x)))
    print("\n## 3번과 겹침 (신호마다)")
    first = lambda w, ok: next((x[0] for x in w if ok(x)), None); c = collections.Counter(); G = collections.defaultdict(list); d = []
    for per, s, en, w in b4:
        a, b = first(w, A), first(w, B); k = "둘 다 없음" if a is None else "1안만" if b is None else "같은 봉" if a == b else "1안이 먼저"
        c[k] += 1
        if a is not None: G[k].append((s, POS[s][DATA[per][s][a + 1][0]]))
        if k == "1안이 먼저": G["  같은 신호 3번"].append((s, POS[s][DATA[per][s][b + 1][0]])); d.append(b - a)
        if a is None and b is None: G["  둘 다 없는 신호 바로"].append((s, POS[s][en["T"]]))
    print(dict(c), "앞선 시간 중앙", sorted(d)[len(d) // 2] if d else 0)
    for k, E in G.items():
        for x in ((.125, .60), (.125, .90)): show(f"{k} 익{x[0]*100:g}/손{x[1]*100:.0f}", st(S1(E, *x, n=99)))
    print("\n## 들어간 자리 — 신호가 대비"); q = sorted(1 - DATA[p][s][first(w, A)][4] / e["e"] for p, s, e, w in b4 if first(w, A) is not None); print([round(100 * q[int(len(q) * z)], 1) for z in (.1, .25, .5, .75, .9)])
    q = sorted(first(w, A) - w[0][0] for p, s, e, w in b4 if first(w, A) is not None); print("신호 뒤 시간", [q[int(len(q) * z)] for z in (.1, .25, .5, .75, .9)])
    print("\n## 대조 — 같은 종목 무작위 시각 뒤 같은 지표 규칙"); r = random.Random(11); rn = []
    for per, s, en in S0 * 5:
        rows = DATA[per][s]
        if len(rows) > 900: k = r.randrange(400, len(rows) - 300); rn.append((per, s, {"T": rows[k][0], "e": rows[k - 1][4], "side": "SHORT"}))
    w = prep(rn)
    for x in ((.10, .60), (.125, .60), (.125, .90)): z = st(S1(entries(w, A), *x, n=999)); print(x, z["n"], round(z["win"], 1), "본전", round(z["be"], 1), "건당", round(z["sum"] / z["n"], 1))
    print("\n## 한 시간 늦게 / 분기별 / 지는 거래")
    for x in ((.10, .60), (.125, .60), (.125, .90)):
        E = entries(b4, A); show(f"1h 늦게 익{x[0]*100:g}/손{x[1]*100:.0f}", st(S1([(s, q + 1) for s, q in E if q + 1 < len(SER[s])], *x))); v = S1(E, *x)
        Z = collections.defaultdict(list); [Z[f"{f(y['T']).year%100}Q{(f(y['T']).month-1)//3+1}"].append(y["p"]) for y in v]; print("  ", " ".join(f"{k}:{len(p)}건{sum(p):+.0f}" for k, p in sorted(Z.items())))
        print("   진 거래", [(y["sym"], f(y["T"]).strftime("%y-%m-%d"), y["why"], round(y["p"])) for y in v if y["p"] <= 0]); h = sorted((y["out"] - y["T"]) / DAY for y in v); print("   보유일 중앙/90%/최장", round(h[len(h)//2], 1), round(h[int(len(h)*.9)], 1), round(h[-1], 1))
