"""사장님 12/15 「vol rsi cci obv macd 볼밴 + 급등초기·지속상승·큰조정·재급등·폭락 패턴을 계속 모니터링하면 성공율 90% 넘길 수 있을 것 같은데 왜 못 찾나」 — 연구 전용(주문 없음).
여섯 지표 × 1시간·4시간·일봉 + 급등 단계 + 비트코인을 한꺼번에 넣고 컴퓨터(그래디언트 부스팅, numpy)가 조합을 찾게 한 뒤, 학습에 안 쓴 해에서 성공률을 잰다.
표본 = 최근 30일 고저 1.5배↑ 종목의 12시간마다. 해 Y 시험: Y 이전 자료만 학습(결과가 Y 로 넘어가는 것 제외), 문턱은 학습 마지막 20% 구간(모형 학습에서 뺌)에서 정함. 종목당 한 번에 한 포지션."""
from obv_macd_study_2026_12_15 import *
import time
TP_ = os.environ["TEMP"]; Y0 = lambda y: int(D(y, 1, 1, tzinfo=Z.utc).timestamp() * 1000)
LB = {"위30 먼저(±30)": (1, .30, .30), "SHORT 익12.5/손60": (-1, .60, .125), "LONG 익12.5/손60": (1, .60, .125), "LONG 익30/손15": (1, .15, .30), "SHORT ±30": (-1, .30, .30)}
def ind(Q, nn):
    """봉별 여섯 지표: 거래량비·RSI6/14·CCI20·OBV위치/평균비·MACD선/막대·볼밴 %b/폭 + 3봉 변화"""
    c, N = Q[:, 3], len(Q); rl = lambda x, k, f: np.concatenate([np.full(min(k - 1, N), np.nan), f(W(x, k), -1)]) if N >= k else np.full(N, np.nan)
    w = Q[:, 4] * c; mw = sma(w, 20); vr = np.full(N, np.nan); vr[1:] = w[1:] / np.maximum(mw[:-1], 1e-12); tp = Q[:, 1:4].mean(1); m = sma(tp, 20); md = np.full(N, np.nan)
    if N >= 20: x = W(tp, 20); md[19:] = np.abs(x - x.mean(1, keepdims=True)).mean(1)
    cci = (tp - m) / np.maximum(.015 * md, 1e-30); ob = np.cumsum(np.sign(np.diff(c, prepend=c[0])) * w); hi, lo = rl(ob, nn, np.max), rl(ob, nn, np.min); op = (ob - lo) / np.maximum(hi - lo, 1e-30); oa = (ob - sma(ob, 20)) / np.maximum(hi - lo, 1e-30)
    mac = ema(c, 12) - ema(c, 26); h = (mac - ema(mac, 9)) / c; mb = sma(c, 20); sd = np.sqrt(np.maximum(sma(c * c, 20) - mb ** 2, 0)); pb = (c - mb) / np.maximum(2 * sd, 1e-30); bw = 4 * sd / mb; ch, cl = rl(Q[:, 1], nn, np.max), rl(Q[:, 2], nn, np.min); pp = (c - cl) / np.maximum(ch - cl, 1e-30)
    d3 = lambda x: np.concatenate([np.full(min(3, N), np.nan), x[3:] - x[:-3]]) if N > 3 else np.full(N, np.nan)
    r6, r14 = rsi(c, 6), rsi(c, 14); return np.stack([vr, rl(vr, 6, np.max), r6, r14, d3(r14), cci, d3(cci), op, oa, d3(op), op - pp, mac / c, h, d3(h), pb, bw, bw / rl(bw, 30, np.max), rl(r14, 10, np.max), rl(r14, 10, np.min)], 1)
IN = ["거래량비", "거래량비6봉최고", "RSI6", "RSI14", "RSI14변화", "CCI", "CCI변화", "OBV위치", "OBV-평균", "OBV변화", "OBV-가격차", "MACD선", "MACD막대", "MACD막대변화", "볼밴%b", "볼밴폭", "볼밴폭/최고", "RSI최고10", "RSI최저10"]
CN = [f"{b} {x}" for b in ("1h", "4h", "일") for x in IN] + ["30일고저비", "고점대비", "저점대비", "고점뒤봉수", "저점뒤봉수", "3일상승", "10일상승", "고점뒤저점대비", "3일전까지고저비"] + ["비트 " + x for x in IN]
def phase(g, dn, up, r3, pre, rb):
    o = np.zeros(len(g), int); o[(g >= 2) & (dn <= -.30) & (rb < .10)] = 3; o[(g >= 2) & (dn <= -.60)] = 5; o[(g >= 2) & (dn <= -.15) & (rb >= .25)] = 4; o[(up >= .5) & (dn > -.15)] = 2; o[(r3 >= .3) & (pre < 1.5) & (dn > -.15)] = 1; return o
PH = {1: "① 급등 초기", 2: "② 지속 상승(고점 근처)", 3: "③ 큰 조정 중(저점 근처)", 4: "④ 조정 뒤 재급등", 5: "⑤ 추가 폭락(고점 −60%↓)", 0: "그 밖"}
def coinX(a):
    s, t, v, (bt, bx) = a; T, Q = agg(t, v, 4); TD, QD = agg(t, v, 24); N = len(T)
    if N < 260: return None
    F1, F4, FD = ind(v, 60), ind(Q, 60), ind(QD, 30); te = T + 4 * H; j = np.where((np.arange(N) >= 200) & (te % (12 * H) == 0))[0]; q = ((te[j] - t[0]) // H).astype(int); k = q < len(t) - 1; j, q = j[k], q[k]
    if not len(j): return None
    rl = lambda x, k, f: np.concatenate([np.full(k - 1, np.nan), f(W(x, k), -1)]); h, l, c = Q[:, 1], Q[:, 2], Q[:, 3]; hi, lo = rl(h, 180, np.max), rl(l, 180, np.min); g = hi / lo; sh = 179 - rl(h, 180, np.argmax); sl_ = 179 - rl(l, 180, np.argmin); pr = lambda x, n: np.concatenate([np.full(n, np.nan), x[:-n]])
    mn = np.array([l[int(i - sh[i]):i + 1].min() if i >= 179 else np.nan for i in range(N)]); r3 = c / rl(l, 18, np.min) - 1; S = np.stack([g, c / hi - 1, c / lo - 1, sh, sl_, r3, c / pr(c, 60) - 1, c / mn - 1, pr(g, 18)], 1)
    ok = g[j] >= 1.5; j, q = j[ok], q[ok]
    if not len(j): return None
    d = np.clip(((te[j] - TD[0]) // DAY - 1).astype(int), 0, len(TD) - 1); b = np.clip(np.searchsorted(bt, te[j], "right") - 1, 0, len(bt) - 1)
    X = np.concatenate([F1[q - 1], F4[j], FD[d], S[j], bx[b]], 1).astype(np.float32); R = np.array([[x for L in LB.values() for x in run(t, v, int(z), L[0], L[1], L[2], None, 30)] for z in q]); m = S[j]
    return s.split("#")[0], t[q], q, X, R[:, ::2].astype(np.float32), t[np.clip(R[:, 1::2].astype(int), 0, len(t) - 1)], phase(m[:, 0], m[:, 1], m[:, 2], m[:, 5], m[:, 8], m[:, 7]), v[q, 0]
def data():
    p = TP_ + "/mlX.pkl"
    if os.path.exists(p): return pickle.load(open(p, "rb"))
    U = pickle.load(open(TP_ + "/surgeU.pkl", "rb")); U = {k: z[:2] for k, z in (U.items() if isinstance(U, dict) else U)}; t, v = U["BTCUSDT"]; TD, QD = agg(t, v, 24); B = (TD + DAY, ind(QD, 30)); o = []
    with Pool(10) as P:
        for r in P.imap_unordered(coinX, [(s, t, v, B) for s, (t, v) in U.items()], 4):
            if r: o.append(r)
    o.sort(key=lambda r: (r[0], r[1][0])); sid = np.concatenate([np.full(len(r[1]), i) for i, r in enumerate(o)]); nm = [r[0] for r in o]; out = (nm, sid, *[np.concatenate([r[i] for r in o]) for i in range(1, 8)]); pickle.dump(out, open(p, "wb"), 4); return out
class GB:
    """로지스틱 그래디언트 부스팅(히스토그램 32칸·깊이 4)"""
    def __init__(s, n=160, lr=.06, dep=4, lam=200., sub=.5, col=.5, seed=1): s.p = (n, lr, dep, lam, sub, col, seed)
    def bins(s, X): return np.stack([np.where(np.isfinite(X[:, i]), np.searchsorted(s.e[i], X[:, i]) + 1, 0) for i in range(X.shape[1])], 0).astype(np.int64)
    def fit(s, X, y):
        n, lr, dep, lam, sub, col, seed = s.p; R = np.random.default_rng(seed); K = 32; s.e = [np.unique(np.nanquantile(X[:, i], np.linspace(0, 1, K - 1)[1:-1])) for i in range(X.shape[1])]; B = s.bins(X); F = np.full(len(y), np.log(y.mean() / (1 - y.mean()))); s.b0 = F[0]; s.T = []; s.imp = np.zeros(X.shape[1])
        for _ in range(n):
            p = 1 / (1 + np.exp(-F)); G, Hs = y - p, p * (1 - p); ix = np.where(R.random(len(y)) < sub)[0]; fs = R.choice(len(B), int(len(B) * col), False); node = np.zeros(len(ix), np.int64); g, hh = G[ix], Hs[ix]; tr = []; Bi = {f: B[f][ix] for f in fs}
            for d in range(dep):
                M = 1 << d; best = np.full(M, 1e-9); bf = np.zeros(M, int); bt = np.full(M, K)
                for f in fs:
                    z = node * K + Bi[f]; a = np.bincount(z, g, M * K).reshape(M, K); b = np.bincount(z, hh, M * K).reshape(M, K); ca, cb = a.cumsum(1), b.cumsum(1); A, C = ca[:, -1:], cb[:, -1:]; gain = ca ** 2 / (cb + lam) + (A - ca) ** 2 / (C - cb + lam) - A ** 2 / (C + lam); gain[(cb < 30) | (C - cb < 30)] = 0; i = gain.argmax(1); w = gain[np.arange(M), i]; u = w > best; best[u] = w[u]; bf[u] = f; bt[u] = i[u]
                for m in range(M): s.imp[bf[m]] += best[m] if bt[m] < K else 0
                tr.append((bf, bt)); bb = np.stack([Bi[f] for f in fs]); pos = {f: i for i, f in enumerate(fs)}; row = np.array([pos.get(f, 0) for f in bf])[node]; node = node * 2 + (bb[row, np.arange(len(ix))] > bt[node])
            A, C = np.bincount(node, g, 1 << dep), np.bincount(node, hh, 1 << dep); leaf = lr * A / (C + lam); s.T.append((tr, leaf)); F += s._t(B, tr, leaf)
        return s
    def _t(s, B, tr, leaf):
        node = np.zeros(B.shape[1], np.int64); r = np.arange(B.shape[1])
        for bf, bt in tr: node = node * 2 + (B[bf[node], r] > bt[node])
        return leaf[node]
    def pred(s, X): B = s.bins(X); return 1 / (1 + np.exp(-(s.b0 + sum(s._t(B, a, b) for a, b in s.T))))
def auc(y, p): r = np.empty(len(p)); r[np.argsort(p)] = np.arange(1, len(p) + 1); a = y.sum(); return (r[y > 0].sum() - a * (a + 1) / 2) / (a * (len(y) - a))
def fold(a):
    li, y = a; nm, sid, T, q, X, R, O, ph, px = data(); tr = np.where((T < Y0(y)) & (O[:, li].max(0) > 0) & (O[:, li] < Y0(y)))[0]; cut = np.quantile(T[tr], .8); fit = tr[(O[tr, li] < cut)]; va = tr[T[tr] >= cut]; te = np.where((T >= Y0(y)) & (T < Y0(y + 1)))[0]; L = (R[:, li] > 0).astype(float)
    m = GB().fit(X[fit], L[fit]); return li, y, te, m.pred(X[te]), m.pred(X[va]), auc(L[te], m.pred(X[te])), m.imp, len(fit), L[fit].mean(), auc(L[fit], m.pred(X[fit]))
def solo(ix, sid, T, O, li):
    o, free = [], {}
    for i in ix[np.argsort(T[ix], kind="stable")]:
        if T[i] > free.get(sid[i], 0): o.append(i); free[sid[i]] = O[i, li]
    return np.array(o, int)
if __name__ == "__main__":
    t0 = time.time(); nm, sid, T, q, X, R, O, ph, px = data(); yr = np.array([D.fromtimestamp(x / 1000, Z.utc).year for x in T]); print("표본", len(T), "종목", len(set(nm)), {y: int((yr == y).sum()) for y in (2023, 2024, 2025, 2026)}, "특징", X.shape[1], f"{time.time()-t0:.0f}s", flush=True); N = list(LB)
    print("\n## 사장님 단계별 — 그 자리에서 30% 위/아래 중 어디를 먼저 갔나(30일 안)")
    for k in (1, 2, 3, 4, 5, 0):
        i = solo(np.where(ph == k)[0], sid, T, O, 0); a, b = R[i, 0], R[i, 4]; print(f"{PH[k]}: {len(i)}번 | 위 먼저 {100*(a>29).mean():.0f}% 아래 먼저 {100*(b>29).mean():.0f}% 둘 다 아님 {100*((a<=29)&(b<=29)).mean():.0f}% | 해별 위 먼저 {[round(100*(a[yr[i]==y]>29).mean()) for y in (2023,2024,2025,2026)]} 아래 먼저 {[round(100*(b[yr[i]==y]>29).mean()) for y in (2023,2024,2025,2026)]}", flush=True)
    with Pool(8) as P: Z_ = P.map(fold, [(li, y) for li in range(5) for y in (2024, 2025, 2026)], 1)
    pickle.dump(Z_, open(TP_ + "/mlZ.pkl", "wb")); print(f"\n## 여섯 지표 전부 + 단계 + 비트코인 → 안 본 해 성공률 ({time.time()-t0:.0f}s)")
    for li, n in enumerate(N):
        print(f"\n### {n}"); z = [x for x in Z_ if x[0] == li]; al = [solo(x[2], sid, T, O, li) for x in z]; print("  구별력 AUC(0.5=동전) 안 본 해", [round(x[5], 3) for x in z], "| 배운 자료", [round(x[9], 3) for x in z]); print("  아무 때나:", " ".join(f"{x[1]}: {len(i)}건 승{100*(R[i,li]>0).mean():.0f}% {R[i,li].mean():+.2f}" for x, i in zip(z, al)))
        for f in (.10, .03, .01, .003):
            s = []; A = []
            for x in z: th = np.quantile(x[4], 1 - f); i = solo(x[2][x[3] >= th], sid, T, O, li); A += list(R[i, li]); s.append(f"{x[1]}: {len(i)}건 승{100*(R[i,li]>0).mean():.0f}% {R[i,li].mean():+.2f}" if len(i) else f"{x[1]}: 0건")
            print(f"  확신 상위 {100*f:g}%: " + " | ".join(s) + (f" ⇒ 합 {len(A)}건 승{100*(np.array(A)>0).mean():.0f}% 건당{np.mean(A):+.2f}" if A else ""))
        im = sum(x[6] / x[6].sum() for x in z) / len(z); print("  많이 쓴 것:", ", ".join(f"{CN[i]} {100*im[i]:.0f}%" for i in np.argsort(-im)[:10]))
