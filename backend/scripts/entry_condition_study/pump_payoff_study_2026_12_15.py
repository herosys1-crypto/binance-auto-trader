"""사장님 12/15 「손익비가 안좋은데 … 손실은 크고 이익이 적으니 성공을 해도 손실이 발생할수 있는 구조」 — 1번·3번 진입은 그대로 두고 청산(손절 폭·익절 방식·확장)만 바꿔 손익비를 잰다.
연구 전용(주문 없음). 인자 seen = 만들 때 쓴 24개월 / unseen = 안 본 자료(2023-01~2024-12-13 · 상장폐지 종목). 동시 3 · 왕복 0.2% · 펀딩비 제외 · 증거금 1,000."""
import sys, numpy as np
import pump_extend_500_study_2026_12_14 as E5
from pump_extend_500_study_2026_12_14 import *
V = [("지금 실주문 방식: 2배·−58% 확장·손절 −60%·25% 사다리", dict(lev=2, add=58., sl=60.)),
     ("2배·확장 없음·손절 −60%(가격 +30%)·사다리", dict(lev=2, sl=60.)),
     ("2배·손절 −40%(가격 +20%)·사다리", dict(lev=2, sl=40.)),
     ("2배·손절 −30%(가격 +15%)·사다리", dict(lev=2, sl=30.)),
     ("2배·손절 −20%(가격 +10%)·사다리", dict(lev=2, sl=20.)),
     ("2배·손절 −30%·전량 익절 +50%(가격 −25%)", dict(lev=2, sl=30., tp=50.)),
     ("2배·손절 −20%·전량 익절 +40%(가격 −20%)", dict(lev=2, sl=20., tp=40.)),
     ("2배·손절 −40%·전량 익절 +60%(가격 −30%)", dict(lev=2, sl=40., tp=60.)),
     ("1배·손절 −30%(가격 +30%)·사다리", dict(lev=1, sl=30.)),
     ("1배·손절 −20%(가격 +20%)·전량 익절 +25%", dict(lev=1, sl=20., tp=25.)),
     ("참고 Fix 547: 1배·익절 12.5%·손절 60%", dict(lev=1, tp=12.5, sl=60.))]
def st2(v):
    p = [x["p"] for x in v]
    if not p: return "0건"
    w = [x for x in p if x > 0]; l = [-x for x in p if x <= 0]; aw, al = np.mean(w or [0]), np.mean(l or [0]); c = pk = dd = 0
    for x in sorted(v, key=lambda y: y["out"]): c += x["p"]; pk = max(pk, c); dd = min(dd, c - pk)
    return (f"{len(p):3d}건 승{100*len(w)/len(p):5.1f}% 평균이익{aw:+5.0f} 평균손실{-al:+5.0f} 손익비{aw/max(al,1e-9):4.2f} "
            f"본전승률{100*al/max(al+aw,1e-9):4.0f}% 합{sum(p):+7,.0f} 건당{np.mean(p):+5.1f} 최악{min(p):+5.0f} 낙폭{dd:+6,.0f}")
if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "seen"
    if which == "unseen":
        import pump548_unseen_2026_12_15 as U5
        U5.inject()
        keep = lambda v: [x for x in v if U5.grp(x["sym"], x["T"]) != U5.G[3]]
    else:
        keep = lambda v: v
    b4 = prep(C.sigs(P0)); print(which, "정점 신호", len(b4), flush=True)
    for nm, g in (("1번", -9), ("3번", .03)):
        E = entries(b4, okf(g, "둘다", 4)); print(f"\n##### {nm} ({which})", flush=True)
        for vn, kw in V: print(f"  {vn:44s} {st2(keep(go(E, 3, **kw)))}", flush=True)
