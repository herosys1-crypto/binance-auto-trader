"""사장님 12/15 「급등 정점 SHORT는 진입한 뒤 잠깐 더 오르고 나서 떨어지는 경우가 많습니다. 이경우에 진입하는걸로 만들어줘」
1번·3번 신호가 난 뒤 바로 들어가지 않고 신호가보다 x% 더 오른 자리(지정가)에서 SHORT — W시간 안에 안 오르면 건너뜀 / 절반 먼저·절반 +x% 자리.
연구 전용(주문 없음). 인자 seen | unseen. 증거금 1,000(나눠 진입은 500+500) · 2배 · 동시 3 · 왕복 0.2% · 펀딩비 뺌 · 지정가가 닿은 봉에서 바로 손절도 봄(불리하게)."""
import sys, numpy as np
import pump_extend_500_study_2026_12_14 as E5
from pump_extend_500_study_2026_12_14 import *
from pump_payoff_study_2026_12_15 import st2
def limit_entries(E, x, W):
    out, miss = [], 0
    for s, q in E:
        rows = SER[s]; L = float(rows[q][1]) * (1 + x / 100); k = next((j for j in range(q, min(len(rows), q + W)) if float(rows[j][2]) >= L), None)
        if k is None: miss += 1; continue
        r = list(rows[k]); r[1] = max(L, float(r[1])); nm = f"{s}#L{x:g}"; SER[nm] = rows[:k] + [r] + rows[k + 1:]; PER[nm] = PER.get(s, []); out.append((nm, k))
    return out, miss
EX = (("손절 −60%(가격 +30%)·사다리", dict(lev=2, sl=60.)), ("손절 −40%(가격 +20%)·사다리", dict(lev=2, sl=40.)))
if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "seen"
    if which == "unseen":
        import pump548_unseen_2026_12_15 as U5
        U5.inject(); keep = lambda v: [x for x in v if U5.grp(x["sym"], x["T"]) != U5.G[3]]
    else: keep = lambda v: v
    b4 = prep(C.sigs(P0)); print(which, "정점 신호", len(b4), flush=True)
    for nm, g in (("1번", -9), ("3번", .03)):
        E = entries(b4, okf(g, "둘다", 4)); print(f"\n##### {nm} ({which}) 신호 {len(E)}건", flush=True)
        for en, kw in EX:
            print(f" -- 청산 {en}")
            print(f"  {'바로 진입(지금)':34s} {st2(keep(go(E, 3, **kw)))}", flush=True)
            print(f"  {'지금 실주문(확장 −58%)':34s} {st2(keep(go(E, 3, add=58., **kw)))}" if kw['sl'] == 60. else "", flush=True)
            for x in (3, 5, 10, 15):
                for W in (24, 72):
                    L, miss = limit_entries(E, x, W); print(f"  {f'+{x}% 오르면 진입 · {W}h 대기':34s} {st2(keep(go(L, 3, **kw)))} · 안 오름 {miss}", flush=True)
                print(f"  {f'절반 바로 + 절반 +{x}% 자리':34s} {st2(keep(go(E, 3, m0=500., amt=500., add=2. * x, **kw)))}", flush=True)
