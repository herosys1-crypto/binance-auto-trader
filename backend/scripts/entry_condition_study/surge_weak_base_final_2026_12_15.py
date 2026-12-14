"""최종 후보(밴드≤12% 포함) 검사 + 지금 BTW·POWER 와 닮은 과거 자리."""
from surge_weak_base_2026_12_15 import *
K = lambda **k: rule(extra=(f"bw <= {k.pop('bw', 12)}",), **k)
print("## 이웃(밴드 포함)")
for bw in (8, 10, 12, 15, 18): line(f"밴드≤{bw}%", K(bw=bw))
for n in (.05, .15, .2): line(f"저점+{n*100:.0f}%안", K(near=n))
for a, b in ((2, 6), (3, 5), (4, 8), (3, 9), (1, 10)): line(f"{a}~{b}일", K(a=a, b=b))
for g in (1.5, 2.5, 3): line(f"급등{g}", K(g=g))
for sl, tp in ((.15, .15), (.15, .3), (.2, .3), (.3, .2), (.3, .4)): line(f"손{sl*100:.0f}/익{tp*100:.0f}", K(sl=sl, tp=tp))
v, x = line("## 최종", K()); b, bx = boot(v), boot(x); p = np.array([y[3] for y in v]); s = np.sort(p); L = m = 0
for y in p: L = L + 1 if y <= 0 else 0; m = max(m, L)
print(f"종목 {len({y[2] for y in v})} · 달 다시뽑기 건당[{b[0]:+.1f},{b[1]:+.1f}] +달{b[3]}/{b[4]} · 초과[{bx[0]:+.1f},{bx[1]:+.1f}] 0이하{bx[2]:.0f}% +달{bx[3]}/{bx[4]} · 상위2%뺌 {s[:-len(s)//50].mean():+.2f} · 밀림0.5% {p.mean()-1:+.2f} 1% {p.mean()-2:+.2f} · 최대연속손실 {m} · 한달 {len(v)/48:.0f}건 · 손절비율 {100*np.mean(p<-29):.0f}% · 보유 중앙 {np.median([(y[1]-y[0])/DAY for y in v]):.0f}일 · 상폐 {np.mean([y[3] for y in v if y[2] not in NOW]):+.1f}")
for n in (3, 5, 10): c = cap(v, n); e = np.cumsum([y[3] * 10 for y in c]); print(f"동시 {n}: {len(c)}건 합 {e[-1]:+,.0f} 낙폭 {(np.maximum.accumulate(e)-e).max():,.0f} 해별 {f(c)}")
mm = {}
for y in v: mm.setdefault(D.fromtimestamp(y[0] / 1000, Z.utc).strftime("%y-%m"), []).append(y[3])
print("최악의 달", [(a, round(np.mean(q), 1), len(q)) for a, q in sorted(mm.items(), key=lambda z: np.mean(z[1])) if len(q) >= 5][:5])
A, meta, XN = pickle.load(open(os.environ["TEMP"] + "/state.pkl", "rb")); M = np.array([(a[0], a[2], a[4]) for a in meta]); yr = np.array([D.fromtimestamp(a / 1000, Z.utc).year for a in M[:, 0]]); c = {n: A[:, i] for i, n in enumerate(XN)}
for nm, k in (("POWER 닮음(급등3배↑·고점뒤 4~12일·고점-30~55%·10일저점 2배↑)", (c["급등크기"] >= 3) & (c["고점뒤 일수"] >= 4) & (c["고점뒤 일수"] <= 12) & (c["고점대비"] < -.3) & (c["고점대비"] > -.55) & (c["저점대비"] >= 1)),
              ("POWER 느슨(저점 1.5배↑)", (c["급등크기"] >= 3) & (c["고점뒤 일수"] >= 4) & (c["고점뒤 일수"] <= 12) & (c["고점대비"] < -.3) & (c["고점대비"] > -.55) & (c["저점대비"] >= .5)),
              ("BTW 닮음(급등4배↑·고점뒤 1~5일·고점-25%안·10일저점 2배↑)", (c["급등크기"] >= 4) & (c["고점뒤 일수"] <= 5) & (c["고점대비"] > -.25) & (c["저점대비"] >= 1)),
              ("BTW 느슨(급등3배·저점1.5배↑)", (c["급등크기"] >= 3) & (c["고점뒤 일수"] <= 5) & (c["고점대비"] > -.25) & (c["저점대비"] >= .5))):
    if k.sum(): print(nm, int(k.sum()), "자리 · LONG(손15/익30)", round(M[k, 1].mean(), 1), "이긴 비율", round(100 * (M[k, 1] > 0).mean()), "% · SHORT(손30/익30)", round(M[k, 2].mean(), 1), round(100 * (M[k, 2] > 0).mean()), "% · 해별 LONG", {y: (round(M[k & (yr == y), 1].mean(), 1), int((k & (yr == y)).sum())) for y in (2023, 2024, 2025, 2026) if (k & (yr == y)).any()})
