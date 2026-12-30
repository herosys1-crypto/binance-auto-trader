"""chart_winrate_study 의 기계 학습 칸 되짚기(사전등록 뒤에 본 탐색 — 채택 근거가 아니라 후보 판단용).
 고정한 판단: 주마다 같은 무게로 평균해도 비용 뒤 이익(주 묶음 90% 하한 > 0) · 2024·25·26 모두 이익 · 가장 좋은 3주를 빼도 이익 → 셋 다여야 가상 후보."""
import chart_winrate_study_2026_12_30 as K
from chart_winrate_study_2026_12_30 import *
from sklearn.ensemble import HistGradientBoostingClassifier as G
s = int(sys.argv[1]); I, t, E, R, B = prep(4); c, a = I["c"], I["atr"]; j = J["syms"].index("BTCUSDT"); one = lambda x: np.repeat(x[:, [j]], c.shape[1], 1)
btc = [one(c / sft(c, k) - 1) for k in (6, 42)] + [one((c - I["e200"]) / a)]
F0 = [c / sft(c, k) - 1 for k in (1, 3, 6, 18, 42, 180)] + [(c - I[k]) / a for k in ("e20", "e50", "e200", "H20", "L20", "H55", "L55", "o")] + [I["rsi"], I["hist"] / a, I["bw"], I["v"] / I["v20"], a / c, (c - I["l"]) / (I["h"] - I["l"]), np.log(I["q"])]
ok = E & np.isfinite(R[s]); tr = ok & ((t >= D("2021-01-01")) & (t < D("2024-01-01") - 31 * 14400))[:, None]; te = ok & (t >= D("2024-01-01"))[:, None]; y = (R[s] > 0) & ok; wk = t // (7 * 86400)
for nm, L in (("BTC 상태 포함", F0 + btc), ("그 종목 차트만", F0)):
    F = np.stack([x.astype("f4") for x in L], -1); m = G(max_iter=300, learning_rate=.03, max_leaf_nodes=31, min_samples_leaf=2000, l2_regularization=10, random_state=0).fit(F[tr], y[tr]); pr = np.full(c.shape, np.nan, "f4"); pr[te] = m.predict_proba(F[te])[:, 1]; ptr = m.predict_proba(F[tr])[:, 1]
    for q in (.99, .95):
        i, k = np.where(te & (pr >= np.quantile(ptr, q))); x = R[s][i, k]; w = wk[i]; u, z = np.unique(w, return_inverse=True); W = np.bincount(z, x) / np.bincount(z); yr = lambda v: [round(float(x[(t[i] >= D(f"{v}-01-01")) & (t[i] < D(f"{v+1}-01-01"))].mean()) * 100, 2)] + [round(float((x[(t[i] >= D(f"{v}-01-01")) & (t[i] < D(f"{v+1}-01-01"))] > 0).mean()) * 100)]
        r = np.random.default_rng(1); lo = np.quantile(W[r.integers(0, len(W), (4000, len(W)))].mean(1), .05); tot = np.bincount(z, x); keep = ~np.isin(z, np.argsort(-tot)[:3]); ys = [yr(v) for v in (2024, 2025, 2026)]; g = [W.mean() > 0 and lo > 0, all(v[0] > 0 for v in ys), x[keep].mean() > 0]
        print("LONG" if s > 0 else "SHORT", nm, f"상위{(1-q)*100:.0f}% {len(x):,}건 {len(u)}주/{152}주 승률 {(x>0).mean()*100:.1f}% 건당 {x.mean()*100:+.2f}% · 주 평균 {W.mean()*100:+.2f}%(하한 {lo*100:+.2f}) 이익 주 {(W>0).mean()*100:.0f}% · 상위3주 비중 {np.sort(tot)[-3:].sum()/tot.sum()*100:.0f}% 빼면 {x[keep].mean()*100:+.2f}% · 해마다[손익,승률] {ys}", [bool(b) for b in g], flush=True)
