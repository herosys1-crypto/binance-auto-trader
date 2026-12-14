"""① 어제 후보(조정 뒤 재상승 LONG)를 안 본 자료(2023-01~2024-11 전부 + 상장폐지)로 재검 ② 「급등 뒤 조정」 상태에서 무엇이 다음 방향을 가르나(해마다 같은 쪽인지)."""
from surge_base_llm_study_2026_12_15 import *
import flow_swing_study_2026_12_15 as FS, flow_swing_filters_2026_12_15 as G
U = ready(); now = {f[:-5] for f in os.listdir("cache_1h_all")}; N = "C3 조정(MA7 아래) 뒤 4h 강세"
def old():
    V = {}
    for s, (t, v, _) in U.items():
        ev, F = build(t, v)
        if not F: continue
        S = (t, v, F); c = G.ctx(S); w = []
        for q, _b in ev[N]:
            if q < len(t):
                i = int((t[q] - F[0]["t"][0]) // DAY) - 1
                if c["dd"][i] >= -.3 and c["big"][i] >= 2.5: w.append((q, True))
        V[s] = (S, {N: w})
    v = FS.trades(V, N, (.15, .30, None, 60), 1); st0 = int(D(2024, 12, 1, tzinfo=Z.utc).timestamp() * 1000)
    for tag, f in (("어제 본 자료(지금 코인 24-12~)", lambda x: x[2].split("#")[0] in now and x[0] >= st0), ("안 본 ①: 23-01~24-11", lambda x: x[0] < st0), ("안 본 ②: 상장폐지 24-12~", lambda x: x[2].split("#")[0] not in now and x[0] >= st0), ("전체", lambda x: True)):
        w = [x for x in v if f(x)]; p = np.array([x[3] for x in w])
        if len(p): b = boot(w); print(f"{tag}: {len(p)}건 승{100*(p>0).mean():.0f}% 건당{p.mean():+.2f} 90%[{b[0]:+.1f},{b[1]:+.1f}] " + " ".join(f"{a}:{np.mean(q):+.1f}({len(q)})" for a, q in Y(w).items() if q))
print("## 어제 후보"); old()
X = {"급등크기": "hi(h,120)/lo(l,180)", "고점대비": "c/hi(h,120)-1", "고점뒤 일수": "since_hi(120)/6", "조정깊이": "lo(l,60)/hi(h,120)-1", "저점대비": "c/lo(l,60)-1", "저점뒤 일수": "since_lo(60)/6", "밴드수축": "bw/hi(bw,120)", "밴드폭": "bw", "거래량마름": "avg(v,12)/hi(avg(v,12),120)", "vr": "vr", "rsi14": "rsi14", "hist": "hist", "20선대비": "c/mb-1",
     "일봉RSI": "D_rsi14", "일봉20선대비": "c/D_mb-1", "일봉20선기울기": "D_mb/prev(D_mb,18)-1", "2일저점/10일저점": "lo(l,12)/lo(l,60)", "급등전 저점대비": "c/lo(l,180)-1"}
rows = []; meta = []; ns = {"__builtins__": {}}
for s, (t, v, E) in U.items():
    T, e = E; ok = np.nan_to_num(eval("(hi(h,120)/lo(l,180) >= 2) & (lo(l,60) < hi(h,120)*0.7) & (since_hi(120) >= 6)", ns, e), nan=0).astype(bool); fx = np.stack([eval(x, ns, e) for x in X.values()], 1); last = -99
    for j in np.where(ok)[0]:
        if j - last < 18 or not np.isfinite(fx[j]).all(): continue                     # 3일에 한 번만
        q = int((T[j] + 4 * H - t[0]) // H); a = run(t, v, q, 1, .15, .30, None, 30); b = run(t, v, q, -1, .15, .15, None, 20); c = run(t, v, q, -1, .30, .30, None, 30)
        if a: rows.append(fx[j]); meta.append((int(t[q]), s, a[0], b[0], c[0])); last = j
A = np.array(rows); M = np.array([(m[0], m[2], m[3], m[4]) for m in meta]); yr = np.array([D.fromtimestamp(x / 1000, Z.utc).year for x in M[:, 0]]); pickle.dump((A, meta, list(X)), open(os.environ["TEMP"] + "/state.pkl", "wb"))
print("\n## 급등 뒤 조정 상태", len(A), "표본 · 해별 LONG 평균", {y: round(M[yr == y, 1].mean(), 2) for y in (2023, 2024, 2025, 2026)}, "SHORT15", {y: round(M[yr == y, 2].mean(), 2) for y in (2023, 2024, 2025, 2026)}, "SHORT30", {y: round(M[yr == y, 3].mean(), 2) for y in (2023, 2024, 2025, 2026)})
for k, n in enumerate(X):
    e = np.quantile(A[:, k], [.2, .4, .6, .8]); g = np.digitize(A[:, k], e); print(f"{n:12s} 경계 {np.round(e, 3)}")
    for nm, col in (("LONG", 1), ("SHORT30", 3)): print(f"    {nm:7s}", " | ".join(f"{M[g == i, col].mean():+.1f} ({'/'.join(f'{M[(g == i) & (yr == y), col].mean():+.0f}' for y in (2023, 2024, 2025, 2026))})" for i in range(5)))
