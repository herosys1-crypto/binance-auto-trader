"""사장님 12/15 「Fix 498·548 자동매매가 손절청산할때 바로 다음 상승이 예상되는 지점에 예약 오더를 넣는 방식으로 찾아줘」
손절되는 순간 손절가보다 u% 위에 SHORT 지정가(예약 주문)를 걸어 둔다 → W시간 안에 닿으면 체결, 아니면 취소. 연구 전용(주문 없음).
손절 표본: ㉠ 1번 실주문 방식(지표 8개 약세 진입·2배·−58% 확장·합친 −60%) ㉡ 498 방식(신호 즉시·2배·−50%) — 4H 신호. 인자 seen | unseen.
재진입 청산: A = 2배·확장 없음·손절 −60%(가격 +30%)·25% 사다리 · B = 1배·손절 −60%(가격 +60%)·사다리. 증거금 1,000 · 왕복 0.2% · 펀딩비 뺌 · 동시 제한 없음(손절 뒤 한 번)."""
import sys, numpy as np
import pump_extend_500_study_2026_12_14 as E5
from pump_extend_500_study_2026_12_14 import *
from pump_payoff_study_2026_12_15 import st2
U = (0.10, 0.20, 0.30, 0.50, 0.75, 1.00); WS = (72, 240)
EX = (("A 2배·손절 −60%·사다리", dict(lev=2, sl=60.)), ("B 1배·손절 −60%·사다리", dict(lev=1, sl=60.)))
def stops(E, kind):
    out = []
    for s, q in E:
        x = run(s, q, lev=2, add=58.) if kind == "548" else run(s, q, lev=2, sl=50.)
        if x["why"] != "손절": continue
        e = float(SER[s][q][1]); ref = (1.5 / (1 / e + .5 / (e * 1.29)) * 1.3 if x["ad"] else e * 1.3) if kind == "548" else e * 1.25
        rows = SER[s]; j = next((k for k in range(q, len(rows)) if int(rows[k][0]) == x["out"] - H), None)
        if j is not None and j + 1 < len(rows): out.append((s, j + 1, ref, x["p"]))
    return out
def limit_at(S, u, W):
    got, miss = [], 0
    for s, j, ref, _ in S:
        rows = SER[s]; L = ref * (1 + u); k = next((z for z in range(j, min(len(rows), j + W)) if float(rows[z][2]) >= L), None)
        if k is None: miss += 1; continue
        r = list(rows[k]); r[1] = max(L, float(r[1])); nm = f"{s}#S{u:g}"; SER[nm] = rows[:k] + [r] + rows[k + 1:]; PER[nm] = PER.get(s, []); got.append((nm, k))
    return got, miss
if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "seen"
    if which == "unseen":
        import pump548_unseen_2026_12_15 as U5
        U5.inject(); keep = lambda v: [x for x in v if U5.grp(x["sym"], x["T"]) != U5.G[3]]; okS = lambda s, j: U5.grp(s, SER[s][j][0]) != U5.G[3]
    else: keep = lambda v: v; okS = lambda s, j: True
    b4 = prep(C.sigs(P0)); print(which, "정점 신호", len(b4), flush=True)
    for kind, E in (("548", entries(b4, okf(-9, "둘다", 4))), ("498", entries(b4, okf(-9, None, 0)))):
        S = [z for z in stops(E, kind) if okS(z[0], z[1])]
        print(f"\n##### ㉠ 1번 실주문 방식 손절" if kind == "548" else "\n##### ㉡ 498 방식(신호 즉시) 손절", f"({which}) {len(S)}건 · 그 손절 합 {sum(z[3] for z in S):+,.0f}", flush=True)
        for en, kw in EX:
            print(f" -- 재진입 청산 {en}")
            for u in U:
                for W in WS:
                    L, miss = limit_at(S, u, W); v = keep([{**run(n, k, **kw), "sym": n} for n, k in L])
                    print(f"  {f'손절가 +{u:.0%} 지정가 · {W}h':28s} {st2(v)} · 안 닿음 {miss}", flush=True)
