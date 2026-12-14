"""「급등 → 조정 → 조용해짐(밴드 좁아짐)」 SHORT — 상태 표에서 네 해 모두 같은 쪽이던 유일한 축. 이웃 값·대조·비용·동시 보유·달 다시뽑기."""
from surge_base_llm_study_2026_12_15 import *
U = ready(); NOW = {f[:-5] for f in os.listdir("cache_1h_all")}
def rule(g=2, d=.7, bw=12, sh=None, extra=(), sl=".30", tp=".30", trail=None, days=30, name=""):
    w = [f"hi(h,120)/lo(l,180) >= {g}", f"lo(l,60) < hi(h,120)*{d}"] + ([f"bw <= {bw}"] if bw else []) + ([f"bw <= hi(bw,120)*{sh}"] if sh else []) + list(extra)
    return R_(name or f"급등{g} 조정{d} 밴드{bw} 수축{sh}", "S", w, sl, tp, trail, days)
def q(r): v = trades(U, r); p = np.array([x[3] for x in v]); y = Y(v); return v, f"{len(p)}건 {p.mean():+.2f} ({'/'.join(f'{np.mean(a):+.1f}' if a else '-' for a in y.values())})"
print("## 이웃: 밴드폭 × 급등크기 (손30/익30)")
for g in (1.5, 2, 2.5, 3, 4): print(f"급등 {g}배:", " | ".join(f"≤{b}% {q(rule(g, .7, b))[1]}" for b in (8, 10, 12, 15, 20)), flush=True)
print("## 조정 깊이·수축 비율"); 
for d in (.8, .7, .6, .5): print(f"조정 {100*(1-d):.0f}%↑:", " | ".join(f"수축≤{s} {q(rule(2, d, None, s))[1]}" for s in (.1, .15, .2, .3)), flush=True)
print("## 손절·익절 (급등2·조정30%·밴드≤12%)")
for sl in (.15, .2, .3, .4, .5): print(f"손{sl*100:.0f}:", " | ".join(f"익{tp*100:.0f} {q(rule(sl=str(sl), tp=str(tp)))[1]}" for tp in (.15, .2, .3, .4, .5)), flush=True)
print("## 방아쇠 더하기")
for n, e in (("없음", ()), ("4h 저점 이탈", ("c < prev(lo(l,18),1)",)), ("20선 아래", ("c < mb",)), ("일봉20선 아래", ("c < D_mb",)), ("일봉20선 하락", ("D_mb < prev(D_mb,18)",)), ("급등전 저점 1.5배 위", ("c > lo(l,180)*1.5",)), ("급등전 저점 2배 위", ("c > lo(l,180)*2",)), ("거래량 마름 ≤.1", ("avg(v,12) <= hi(avg(v,12),120)*0.1",))): print(n, q(rule(extra=e))[1], flush=True)
B = rule(name="기본: 급등2·조정30%·밴드≤12%·손30/익30"); print("## 기본"); v = show(U, B)
for tag, f in (("상장폐지 코인", lambda x: x[2] not in NOW), ("지금 코인", lambda x: x[2] in NOW)): w = [x for x in v if f(x)]; print(tag, len(w), round(np.mean([x[3] for x in w]), 2))
C = R_("대조: 급등 없이 밴드≤12%", "S", ["bw <= 12", "hi(h,120)/lo(l,180) < 1.5"], ".30", ".30", None, 30); show(U, C, ctl=False)
R = random.Random(2); ks = list(U); c = []                                                                  # 같은 시각 아무 코인 SHORT = 시장 몫
for x in v:
    g = 0
    while g < 3:
        t, w, _ = U[R.choice(ks)]; i = int((x[0] - t[0]) // H)
        if 720 <= i < len(t): c.append((x[0], x[0], "", run(t, w, i, -1, .3, .3, None, 30)[0], "", i)); g += 1
p = np.array([x[3] for x in v]); m = np.array([x[3] for x in c]).reshape(-1, 3).mean(1); ex = [(a[0], 0, "", a[3] - b, "", 0) for a, b in zip(v, m)]; b = boot(ex)
print(f"시장 몫(같은 시각 아무 코인 SHORT) {m.mean():+.2f} · 초과 {p.mean()-m.mean():+.2f} 90%[{b[0]:+.1f},{b[1]:+.1f}] 해별", {y: round(np.mean(a), 1) for y, a in Y(ex).items()})
for n in (3, 5, 10): w = cap(v, n); e = np.cumsum([y[3] * 10 for y in w]); print(f"동시 {n}: {len(w)}건 합 {e[-1]:+,.0f} USDT(1,000씩·1배) 낙폭 {(np.maximum.accumulate(e)-e).max():,.0f}")
