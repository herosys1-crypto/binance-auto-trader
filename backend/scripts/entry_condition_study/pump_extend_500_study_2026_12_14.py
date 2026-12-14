"""사장님 12/14 「진입 1000 → −58% 에서 500 확장 → 전체 1500 이 −60% 면 손절 · 수익은 TP1 25% 부터 분할 익절」 — 1번·3번 진입(보조지표 4개 × 1h·4h)에 그대로 넣어 재생.
연구 전용(주문 없음). 24개월 · 동시 3 · 왕복 0.2% · 펀딩비 제외 · ROI 는 증거금 대비 · 같은 봉이면 불리한 쪽(확장·손절) 먼저 · 확장한 봉에서는 익절 안 봄 · 60일 기한.
확장 해석 A=수량도 늘림(평단이 올라감) · B=증거금만 넣음(수량 그대로, 손절 = 합친 증거금의 60%). 확장 조건 gate: 닿을 때 지난 1시간봉에서 1h·4h 네 지표 중 약세 몇 개 이상."""
import sys
sys.path.insert(0, "../..")
from pump_4h_winrate_study_2026_12_14 import *
from pump_confirm_indicator_study_2026_12_14 import IX, feats, bear
from app.services import pump_flip_confirm as CF
FEE = .001
PER = {}
for p in ("old", "new"):
    for s, r in DATA[p].items(): PER.setdefault(s, []).append((p, r[0][0] if r else 0, r[-1][0] if r else 0))
def nbear(s, t):
    """t(봉 시작) 직전에 마감한 1시간봉의 (1h 약세 수, 4h 약세 수)"""
    for p, a, b in PER[s]:
        if a <= t - H <= b and t - H in IX[p][s]:
            f1, f4 = feats(p, s); x, y = bear(f1[IX[p][s][t - H]]), bear(f4.get(t // (4 * H) * 4 * H)); return sum(x or ()), sum(y or ())
    return 0, 0
def run(s, q, lev=1, tp="lad", sl=60., add=None, amt=500., mode="A", gate=0, m0=1000.):
    rows = SER[s]; e = float(rows[q][1]); T = rows[q][0]; m = m0; qty = m * lev / e; avg = e; real = -FEE * m * lev; k = 0; peak = -1e9; done = add is None; ad = False
    roi = lambda px: 100 * qty0() * (avg - px) / m
    full = [qty]                                                    # ROI 기준 수량 = 익절 전 전체
    def qty0(): return full[0]
    pxr = lambda r: avg - r / 100 * m / full[0]
    def fin(px, t, why):
        pnl = real + qty * (avg - px) - FEE * qty * px
        return dict(p=max(pnl, -m), T=T, out=t, why=why, ad=ad, k=k)
    c = e
    for r in rows[q:]:
        t = int(r[0]); o, h, l, c = map(float, r[1:5]); te = t + H; hit = False
        if not done and k == 0 and h >= pxr(-add):
            done = True; a = max(o, pxr(-add)); n = nbear(s, t)
            if (n[0] + n[1]) >= gate:
                ad = hit = True
                if mode == "A": x = amt * lev / a; avg = (avg * full[0] + a * x) / (full[0] + x); full[0] += x; qty += x; real -= FEE * amt * lev
                m += amt
        S = pxr(-sl)
        if h >= S: return fin(max(o, S) if not hit else S, te, "손절")
        if hit: continue
        if tp != "lad":
            if l <= pxr(tp): return fin(pxr(tp), te, "익절")
        else:
            if k and roi(h) <= peak - CF.TRAIL: return fin(max(pxr(peak - CF.TRAIL), o), te, "추적")
            while k < len(CF.TP_LADDER) and l <= pxr(CF.TP_LADDER[k]):
                w = qty * CF.TP_PART; px = pxr(CF.TP_LADDER[k]); real += w * (avg - px) - FEE * w * px; qty -= w; k += 1
            peak = max(peak, roi(l))
            if k and roi(c) <= peak - CF.TRAIL: return fin(c, te, "추적")
        if te - T >= 60 * DAY: return fin(c, te, "기한")
    return fin(c, te, "OPEN")
def go(E, n=3, **kw): return cap([{**run(s, q, **kw), "sym": s} for s, q in E], n)
def line2(nm, E, O, **kw):
    v = go(E, **kw); z = st(v); o = st(go(O, **kw)); A = [x for x in v if x["ad"]]
    print(f"{nm:44s} {z['n']:3d}건 승{z['win']:5.1f}(본전{z['be']:4.1f}) 합{z['sum']:+6.0f} 앞{z['sa']:+6.0f} 최근{z['sb']:+6.0f} 최악{z['worst']:+6.0f} 낙폭{z['dd']:+6.0f} 부트5%{boot(z['p'])[0]:+6.0f} | 확장 {len(A):2d}회 이김{sum(x['p']>0 for x in A):2d} 합{sum(x['p'] for x in A):+6.0f} | 표본밖 {o['n']}건 {o['win']:.0f}% {o['sum']:+.0f}")
if __name__ == "__main__":
    b4 = prep(C.sigs(P0)); bx = prep(C.sigs(replace(P0, rise48=1.5, rsi=75.0))); kk = {(p, s, e["T"]) for p, s, e, _ in b4}
    only = [z for z in bx if (z[0], z[1], z[2]["T"]) not in kk]
    for nm, g, t0 in (("1번", -9, 10.), ("3번", .03, 12.5)):
        E, O = entries(b4, okf(g, "둘다", 4)), entries(only, okf(g, "둘다", 4)); print(f"\n##### {nm} (진입 = 네 지표 1h·4h 모두 약세)")
        line2(f"지금 1배·익절 {t0:g}% 전량·손절 60", E, O, tp=t0)
        for lev in (1, 2):
            print(f"-- {lev}배 (TP1 25% = 가격 {25/lev:g}% · 손절 −60% = 가격 +{60/lev:g}%)")
            line2("분할 익절 · 확장 없음", E, O, lev=lev)
            line2("★ 말씀대로 A 수량 확장 −58%", E, O, lev=lev, add=58.)
            line2("★ 말씀대로 B 증거금만 −58%", E, O, lev=lev, add=58., mode="B")
            for gg in (4, 6, 8): line2(f"A + 지표 {gg}/8 약세일 때만 확장", E, O, lev=lev, add=58., gate=gg)
            for a in (20., 30., 40., 50.): line2(f"A 확장을 −{a:.0f}% 에서", E, O, lev=lev, add=a)
            line2("처음부터 1500 · 확장 없음", E, O, lev=lev, m0=1500.)
            line2(f"확장 A −58% + 전량 익절(가격 {t0:g}%)", E, O, lev=lev, add=58., tp=t0 * lev)
            line2(f"확장 없음 + 전량 익절(가격 {t0:g}%)", E, O, lev=lev, tp=t0 * lev)
