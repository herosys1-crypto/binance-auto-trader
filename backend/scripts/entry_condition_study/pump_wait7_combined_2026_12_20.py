"""pump_wait7_entry 의 실제 운영 모양: 같은 신호를 두 갈래(바로 신호가 / 지표 확인 신호가)가 각자 7% 기다리고 먼저 닿은 쪽만 산다. + LONG −7%. 인자 seen|unseen. 연구 전용(주문 없음)."""
import sys
from pump_wait7_entry_2026_12_20 import *
from pump_rise_entry_study_2026_12_15 import limit_entries
which = sys.argv[1]; keep = lambda v: v
if which == "unseen":
    import pump548_unseen_2026_12_15 as U5
    U5.inject(); keep = lambda v: [x for x in v if U5.grp(x["sym"], x["T"]) != U5.G[3]]
E5.nbear = lambda s, t: (0, 0)          # 확장 조건 gate=0 이라 값은 쓰이지 않는다
KW = dict(lev=2, add=58., amt=500., mode="A", sl=60.)
b4 = prep(C.sigs(P0)); ok = okf(-9, "둘다", 4); now, w7 = [], []
for per, s, en, w in b4:
    j = POS[s][en["T"]]; e = float(en["e"]); rows = SER[s]
    g = next((x[0] for x in w if ok(x)), None); q2 = POS[s][DATA[per][s][g + 1][0]] if g is not None else None
    now.append({**sim(rows, j, float(rows[j][1]), "SHORT", 25, False), "sym": s})
    a, _ = place([(s, j, e)], "SHORT", 7, 72); b = place([(s, q2, float(rows[q2][1]))], "SHORT", 7, 72)[0] if q2 is not None else []
    if a and (not b or a[0][1] <= b[0][1]): _, q, px, f = a[0]; w7.append({**sim(rows, q, px, "SHORT", 25, f), "sym": s, "arm": "바로"})
    elif b:
        L, _ = limit_entries([(s, q2)], 7, 72); w7.append({**E5.run(*L[0], **KW), "sym": s, "arm": "지표"})
E = events("LONG"); lg = [{**sim(SER[s], q, px, "LONG", 15, f), "sym": s} for s, q, px, f in place(E, "LONG", 7, 72)[0]]
print(which); print("지금(바로 먼저)            ", st2(cap(keep(now), 3))); print("+7% 두 갈래 먼저 닿은 쪽   ", st2(cap(keep(w7), 3)))
for a in ("바로", "지표"): print("   그중", a, st2([x for x in cap(keep(w7), 3) if x["arm"] == a]))
print("LONG −7%                   ", st2(cap(keep(lg), 3))); v = cap(keep(w7 + lg), 3); print("SHORT+LONG 합 (동시 3)      ", st2(v), "· 다시뽑기 90%", "[%+.0f, %+.0f]" % boot([x["p"] for x in v])); n = [x["p"] for x in cap(keep(now), 3)]; print("지금 다시뽑기 90%", "[%+.0f, %+.0f]" % boot(n))
