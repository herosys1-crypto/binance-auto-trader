"""「OBV 가 버티나 무너졌나」를 매매에 쓰는 네 가지 방법 (2026-12-31 사장님 「이런 자료를 찾아서 이걸 활용하는 방법을 찾아줘」).

사전등록(돌리기 전 고정 · Claude가 정함). OBV 되돌림 = (폭등 중 OBV 최고 − 지금) ÷ (최고 − 폭등 시작). 폭등 시작 = 7일 고점 앞 7일의 저점(4시간봉).
 ⚠️ 새 고점 비율이 갈린다는 것은 이미 2021~2026-11 전체에서 봤다 → 아래는 「손익으로 이어지나」의 시험이다.
 U1 LONG: 3배 폭등 뒤 첫 꺾임(고점 −15%)에서 되돌림이 10%·25% 미만이면 산다. 익절 = 그 고점, 손절 −15·−25·−35%, 최장 14일 (6칸)
 U2 SHORT: 되돌림 50% 이상일 때 자리 A·B·C 에서 판다. 손절 A·B +35% · C 반등 고점 2% 위, 익절 없음(7일) / −25% (6칸)
   고르기 2021~2023 15건 이상 중 평균 1등 하나씩 → 확인 2024~2026-11: 평균 > 0 · 월 묶음 90% 하한 > 0 · 가장 좋은 3개월 빼도 이익 · 40건 이상
 U3 1번 실주문(L0 그대로): 진입 직전 되돌림이 10·25·50% 이상일 때만 진입. 통과 = seen·unseen 둘 다 건당 손익이 거르기 전보다 좋고 합계 > 0, 남은 건수 30% 이상
 U4 새 최고점 사다리(100/300/1,200/2,400 · 간격 50% · 손절 없음 = 지금 설정): 모든 단계에 같은 거르기. 통과 = 2020-07~23 · 2024~ 둘 다 1,000 넘게 잃은 비율이 줄고 순환당 평균이 줄지 않음
비용 0.14%(U1·U2) · 실제 펀딩. 주문 없음 · 연구 전용. 실행: … u12 | u3 seen | u3 unseen | u4"""
import os, sys, json
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)


def drop4(h, l, c, v, i):
    """4시간봉 i 마감까지만 보고 계산. v = 코인 수."""
    s = max(1, i - 41); p = s + int(np.argmax(h[s:i + 1])); b = max(1, p - 42); a = b + int(np.argmin(l[b:p + 1])); o = np.cumsum(np.sign(c[a:i + 1] - c[a - 1:i]) * v[a:i + 1]); mx = o.max(); return (mx - o[-1]) / max(mx, 1e-9) if mx > 0 else 1.0


def obvdrop(c, q, a, i):
    v = np.cumsum(np.sign(np.diff(c, prepend=c[0])) * q / c); mx = v[a:i + 1].max(); return ((mx - v[i]) / max(mx - v[a], 1e-9),)      # 앞 확인(덧붙임)과 같은 식


def u12():
    import last_peak_study_2026_12_31 as X
    J = X.J; t0 = J["t0"] * 3600; R = {}; rng = np.random.default_rng(1)
    for j, s in enumerate(J["syms"]):
        o, h, l, c, q, ok = X.bars4(j, t0)
        if ok.sum() < 200: continue
        f = np.where(ok)[0]; a0, z0 = f[0], f[-1] + 1; o, h, l, c, q, ok = (x[a0:z0] for x in (o, h, l, c, q, ok)); t = t0 + np.arange(a0, z0) * 14400; g = c[np.maximum.accumulate(np.where(np.isfinite(c), np.arange(len(c)), 0))]; o, h, l, c = (np.where(np.isfinite(x), x, g) for x in (o, h, l, c)); q = np.nan_to_num(q); ev = X.scan(o, h, l, c, q, ok); kf, rf = X.fund(s) if ev else (0, 0)
        for z, i, p, a, st in ev:
            if i + 1 >= len(c) or t[i] < 1609459200 or t[i] >= 1796083200 - 14 * 86400: continue
            e = o[i + 1]; d = obvdrop(c, q, a, i)[0]; fd = lambda k: rf[slice(*np.searchsorted(kf, [t[i + 1] // 3600 + 1, t[k] // 3600 + 5]))].sum() if len(kf) else 0.
            if z == "A" and d < .25 and h[p] > e * 1.02:
                for S_ in (.15, .25, .35):
                    r = None; m = min(len(c) - 1, i + 84)
                    for k in range(i + 1, m + 1):
                        if l[k] <= e * (1 - S_): r = min(e * (1 - S_), o[k]) / e - 1; break
                        if h[k] >= h[p]: r = h[p] / e - 1; break
                    if r is None: k = m; r = c[k] / e - 1
                    for D in (.1, .25):
                        if d < D: R.setdefault(("LONG", f"되돌림<{D:.0%} 손절{S_:.0%}"), []).append((t[i], r - .0014 - fd(k)))
            if d >= .5:
                st = st or e * 1.35
                if st <= e: continue
                for tp in (None, .25):
                    r = None; m = min(len(c) - 1, i + 42)
                    for k in range(i + 1, m + 1):
                        if h[k] >= st: r = 1 - max(st, o[k]) / e; break
                        if tp and l[k] <= e * (1 - tp): r = tp; break
                    if r is None: k = m; r = 1 - c[k] / e
                    R.setdefault(("SHORT", f"자리{z} 익절{'없음' if tp is None else '25%'}"), []).append((t[i], r - .0014 + fd(k)))
    for sd in ("LONG", "SHORT"):
        T = []
        for (a, nm), v in R.items():
            if a == sd: v = np.array(v); s = v[:, 0] < 1704067200; T.append((v[s, 1].mean() if s.sum() >= 15 else -9, nm, v, s))
        for k, (g, nm, v, s) in enumerate(sorted(T, key=lambda x: -x[0])):
            w = v[~s]; m = (w[:, 0] // 2629800).astype(int); u, z = np.unique(m, return_inverse=True); A, B = np.bincount(z, w[:, 1]), np.bincount(z); ix = rng.integers(0, len(u), (3000, len(u))); lo = np.quantile(A[ix].sum(1) / B[ix].sum(1), .05); kp = ~np.isin(z, np.argsort(-A)[:3]); yy = [w[(w[:, 0] >= a) & (w[:, 0] < b), 1].mean() * 100 for a, b in ((1704067200, 1735689600), (1735689600, 1767225600), (1767225600, 9e9))]
            print(f"{'★' if k == 0 else ' '}{sd} {nm}: 고르기 {s.sum()}건 {v[s,1].mean()*100:+.1f}% → 확인 {len(w)}건 승률 {(w[:,1]>0).mean()*100:.0f}% 평균 {w[:,1].mean()*100:+.1f}% 하한 {lo*100:+.1f} 3개월 빼면 {w[kp,1].mean()*100:+.1f} 해마다 {'/'.join(f'{y:+.1f}' for y in yy)}", flush=True)


def u3(mode):
    src = open(os.path.join(HERE, "pump1_live_exact_2026_12_23.py"), encoding="utf-8").read(); sys.argv = ["x", mode]
    a, b = src.split('day = lambda t: time.strftime'); a = a.replace('"why": r["why"] or "보유"}', '"why": r["why"] or "보유", "d": _dr(rows, x[0])}')
    def _dr(rows, T):
        n = [r for r in rows if r[0] + 3600000 <= T][-100 * 4:]; k0 = next(i for i, r in enumerate(n) if r[0] % 14400000 == 0); n = n[k0:]; n = n[:len(n) // 4 * 4]; z = np.array([r[1:6] for r in n], "f8").reshape(-1, 4, 5); return drop4(z[:, :, 1].max(1), z[:, :, 2].min(1), z[:, 3, 3], z[:, :, 4].sum(1), len(z) - 1)
    a = a[:a.index("CELLS = {")] + 'CELLS = {"L0": lambda E, D: two_arm(E, D, 0.25, None)}\n' + a[a.index("def live_cap("):]
    g = {"__name__": "u3", "__file__": os.path.join(HERE, "pump1_live_exact_2026_12_23.py"), "_dr": _dr}; exec(compile(a, "u3", "exec"), g); X = [r["L0"] for _, _, r in g["sigs"] if "L0" in r]; print("####", mode, "진입", len(X), "되돌림 사분위", np.round(np.quantile([x["d"] for x in X], [.1, .25, .5, .75, .9]), 2))
    for D in (0, .1, .25, .5):
        v, _ = g["live_cap"]([x for x in X if x["d"] >= D]); p = np.array([x["p"] for x in v]); print(f"  되돌림 ≥{D:.0%}: {len(p)}건 승 {(p>0).mean()*100:.0f}% 합 {p.sum():+,.0f} 건당 {p.mean():+.1f} 최악 {p.min():+.0f}")
    for a_, b_ in ((0, .1), (.1, .25), (.25, .5), (.5, 9)):
        p = np.array([x["p"] for x in X if a_ <= x["d"] < b_]); print(f"  칸 {a_:.0%}~{b_:.0%}: {len(p)}건" + (f" 승 {(p>0).mean()*100:.0f}% 건당 {p.mean():+.1f}" if len(p) else ""))


def u4():
    src = open(os.path.join(HERE, "newpeak_ladder_safe_entry_study_2026_12_28.py"), encoding="utf-8").read()
    src = src.replace('FN = ["없음"', 'FN = ["없음", "OBV10", "OBV25", "OBV50"] + ["x"').replace("for fi in range(8) for gap in (.25, .5, 1.)]", "for fi in range(4) for gap in (.5,)]").replace("    FL = [np.ones(m, bool), age,", "    vv = B['q'] / np.maximum(B['c'], 1e-12); dr = np.array([drop4(B['h'], B['l'], B['c'], vv, k) if k > 43 and rev[k] else 0. for k in K]); FL = [np.ones(m, bool), dr >= .1, dr >= .25, dr >= .5, age,").replace("import newpeak_ladder_study_2026_12_27 as P", "import newpeak_ladder_study_2026_12_27 as P\nfrom obv_hold_use_study_2026_12_31 import drop4")
    p = os.path.join(os.environ["OUTDIR"], "u4_tmp.py"); open(p, "w", encoding="utf-8").write(src.replace("os.path.dirname(os.path.abspath(__file__))", repr(HERE))); import subprocess; subprocess.run([sys.executable, "-W", "ignore", p], check=True)


if __name__ == "__main__": u12() if sys.argv[1] == "u12" else u3(sys.argv[2]) if sys.argv[1] == "u3" else u4()
