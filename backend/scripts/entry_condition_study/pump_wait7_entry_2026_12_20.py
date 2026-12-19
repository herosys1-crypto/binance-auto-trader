"""사장님 12/20 「fix 498.548 자동매매는 숏신호가 나오고 +7%가 더 상승하면 포지션에 진입 롱신호가 나오고 -7%가 더 하락하면 포지션에 진입으로 수정해줘」
1번(급등 정점 4H) SHORT·LONG 신호가에서 바로 들어가지 않고 SHORT 는 +x%, LONG 은 −x% 지정가 자리에서만 진입(W시간 안에 안 닿으면 건너뜀).
청산 = 실주문 그대로: 2배 · TP1 ROI 25% 부터 5%p 간격 25%씩 · 최고 ROI −5%p 추적 · 손절 = 실제 진입가에서 가격 sl%.
연구 전용(주문 없음). 인자 seen | unseen. 증거금 1,000 · 동시 3(방향 합쳐) · 왕복 0.2% · 펀딩비 뺌 · 체결된 1시간봉에서는 손절만 본다(불리하게) · 60일 기한."""
import sys
from dataclasses import replace
import pump_extend_500_study_2026_12_14 as E5
from pump_extend_500_study_2026_12_14 import *
from pump_payoff_study_2026_12_15 import st2

def sim(rows, q, px, side, sl, fill_bar, lev=2, m=1000.):
    g = -1 if side == "SHORT" else 1; qty = m * lev / px; left = 1.; real = -FEE * m * lev; k = 0; peak = -1e9; S = px * (1 + g * -sl / 100)
    roi = lambda p: g * (p / px - 1) * 100 * lev
    at = lambda r: px * (1 + g * r / 100 / lev)
    fin = lambda p, t, why: dict(p=max(real + left * qty * (g * (p - px)) - FEE * left * qty * p, -m), T=rows[q][0], out=t, why=why)
    for n, r in enumerate(rows[q:]):
        o, h, l, c = map(float, r[1:5]); te = int(r[0]) + H; bad, good = (h, l) if side == "SHORT" else (l, h)
        if g * (bad - S) <= 0: return fin(S if n == 0 and fill_bar else (max(o, S) if side == "SHORT" else min(o, S)), te, "손절")
        if n == 0 and fill_bar: continue
        if k and roi(bad) <= peak - CF.TRAIL: p = at(peak - CF.TRAIL); return fin(max(p, o) if side == "SHORT" else min(p, o), te, "추적")
        while k < len(CF.TP_LADDER) and roi(good) >= CF.TP_LADDER[k]:
            w = left * CF.TP_PART; p = at(CF.TP_LADDER[k]); real += w * qty * g * (p - px) - FEE * w * qty * p; left -= w; k += 1
        peak = max(peak, roi(good))
        if k and roi(c) <= peak - CF.TRAIL: return fin(c, te, "추적")
        if te - rows[q][0] >= 60 * DAY: return fin(c, te, "기한")
    return fin(c, te, "OPEN")

def place(E, side, x, W):
    out, miss = [], 0; g = 1 if side == "SHORT" else -1
    for s, j, e in E:
        rows = SER[s]
        if x == 0: out.append((s, j, float(rows[j][1]), False)); continue
        L = e * (1 + g * x / 100); q = next((k for k in range(j, min(len(rows), j + W)) if (float(rows[k][2]) >= L if g > 0 else float(rows[k][3]) <= L)), None)
        if q is None: miss += 1; continue
        o = float(rows[q][1]); out.append((s, q, max(L, o) if g > 0 else min(L, o), True))
    return out, miss

def events(side):
    p = replace(P0, long_max_dip=.3); out = []
    for per, d in DATA.items():
        for s in d:
            b = C.BARS[per][s]
            for en in C.A.entries(s, b, [PF.is_peak_signal(b, i, p) for i in range(len(b))], p, False):
                if en["side"] == side and en["T"] in POS[s]: out.append((s, POS[s][en["T"]], float(en["e"])))
    return sorted(set(out))

if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "seen"; keep = lambda v: v
    if which == "unseen":
        import pump548_unseen_2026_12_15 as U5
        U5.inject(); keep = lambda v: [x for x in v if U5.grp(x["sym"], x["T"]) != U5.G[3]]
    S0, L0 = events("SHORT"), events("LONG"); b4 = prep(C.sigs(P0)); G2 = [(s, q, float(SER[s][q][1])) for s, q in entries(b4, okf(-9, "둘다", 4))]
    R = {}
    def show(nm, E, side, x, W, sl):
        T, miss = place(E, side, x, W); v = keep([{**sim(SER[s], q, px, side, sl, f), "sym": s} for s, q, px, f in T]); R[nm, x, W, sl] = v
        print(f"  {('바로' if not x else f'{x}% 더 · {W}h'):12s} 손절 {sl:g}% {st2(cap(v, 3))} · 안 닿음 {miss}", flush=True)
    print(f"#### {which} · SHORT 신호 {len(S0)} · 지표확인 SHORT {len(G2)} · LONG 신호 {len(L0)}")
    for nm, E, side, sls in (("SHORT 바로 갈래(Fix 565)", S0, "SHORT", (25, 30)), ("SHORT 지표 확인 갈래(Fix 548, 확장 없음)", G2, "SHORT", (25, 30)), ("LONG 돌파", L0, "LONG", (15, 25))):
        print(f"\n## {nm}")
        for sl in sls:
            show(nm, E, side, 0, 0, sl)
            for x in (3, 5, 7, 10):
                for W in ((24, 72, 120, 240) if x == 7 else (72,)): show(nm, E, side, x, W, sl)
