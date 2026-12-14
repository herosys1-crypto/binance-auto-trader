"""순간 급등 ① 유일 통과칸·상위 칸을 들어갈 때·나올 때 모두 미끄러지게 ② 들고 있을 때 방어 — 548 손절이 1분봉에서 얼마나 빨리·크게 지나갔나 ③ 급등 중엔 −58% 확장을 하지 않으면. 연구 전용."""
from pump_flash_spike_study_2026_12_14 import *
G = groups(); base = [s for s in list(SER) if "@" not in s]
EV = [(s, k, event(s, k)) for s in base for k in spikes(s, 168, len(SER[s]))]; EV = [x for x in EV if x[2]]
EA = sorted({(s, k) for J in G.values() for s, j, r in J for k in spikes(s, j, j + 240)}); EA = [(s, k, z) for s, k in EA if (z := event(s, k))]
print("## ① 들어갈 때·나올 때 각각 미끄러짐 (2배·명목 2,000)")
for how, ex in (("닿자마자", "꼭대기50"), ("−10%", "꼭대기50"), ("−10%", "548"), ("−5%", "꼭대기50")):
    for nm, v in (("ⓑ", EV), ("ⓐ", EA)):
        t = [tr(s, b, *z, ex, 0.) for s, k, (b, lo, i0) in v if (z := enter(b, lo, i0, how, 1.5))]; o = []
        for sp in (0., .003, .005, .01): z = st(cap([{**x, "p": x["p"] - 4000 * sp} for x in t], 3)); o.append(f"{sp:.1%}: {z['sum']:+.0f}(앞{z['sa']:+.0f} 최근{z['sb']:+.0f})")
        print(f"  {how} {ex} {nm} {z['n']}건 |", " · ".join(o))
b4 = prep(C.sigs(P0)); bx = prep(C.sigs(replace(P0, rise48=1.5, rsi=75.0)))
print("\n## ② 548 손절 13건: 손절선을 지나간 1분봉")
E1 = entries(b4, okf(-9, "둘다", 4)); ov = []
for s, q in E1:
    x = run(s, q, lev=2, add=58.)
    if x["why"] != "손절": continue
    e = float(SER[s][q][1]); S0 = 1.5 / (1 / e + .5 / (e * 1.29)) * 1.3; b = k1(s, x["out"] - 13 * H); i = next((i for i, y in enumerate(b) if y[2] >= S0 and y[0] >= x["out"] - H), None)
    if i is None: print("  ", s, "1분봉 없음"); continue
    a = next((n for n in range(i, -1, -1) if b[n][2] < e * 1.29), None); ov.append((b[i][4] / S0 - 1, b[i][2] / S0 - 1))
    print(f"   {s[:-4]:8s} 진입 뒤 {(b[i][0]-SER[s][q][0])/H:4.0f}시간 · +29%→손절 {i-a if a is not None else '720+'}분 · 직전 60분 상승 {S0/min(y[3] for y in b[max(0,i-60):i+1])-1:+.0%} · 손절 1분봉 종가 {ov[-1][0]:+.1%} 고가 {ov[-1][1]:+.1%}")
print("   중앙 종가", f"{Q.median(x[0] for x in ov):+.1%}", "최악 고가", f"{max(x[1] for x in ov):+.1%}")
print("\n## ③ 확장 자리(+29%)까지의 속도별 — 확장 함 / 안 함(−60% 손절 그대로)")
for nm, pp, g in (("1번", b4, -9), ("3번", b4, .03), ("완화 전체", bx, -9)):
    rows = []
    for s, q in entries(pp, okf(g, "둘다", 4)):
        x = run(s, q, lev=2, add=58.); y = run(s, q, lev=2)
        if not x["ad"]: continue
        e = float(SER[s][q][1]); k = next(k for k in range(q, len(SER[s])) if float(SER[s][k][2]) >= e * 1.29); sp = 1.29 * e / min(float(SER[s][max(0, k - 2)][3]), float(SER[s][k - 1][3])) - 1; rows.append((sp, x["p"], y["p"]))
    for lo, hi in ((-9, .1), (.1, .2), (.2, .3), (.3, 9)):
        r = [z for z in rows if lo <= z[0] < hi]; print(f"  {nm} 직전 2~3시간 상승 {max(lo,0):.0%}~{hi if hi<9 else 9.99:.0%}: {len(r)}건 확장 {sum(z[1] for z in r):+.0f}(이김 {sum(z[1]>0 for z in r)}) · 확장 안 함 {sum(z[2] for z in r):+.0f}(이김 {sum(z[2]>0 for z in r)})")
