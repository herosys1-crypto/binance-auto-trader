"""horizon_team_study 를 본 뒤 정한 작은 크기(거래마다 1·2%)의 나쁜 조건 시험 — 결과를 본 뒤 고른 크기라 합격 판정이 아니라 참고용. 주문 없음."""
import os, sys, time, pickle
import numpy as np
from concurrent.futures import ProcessPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path[:0] = [HERE, os.path.join(HERE, "..", "..")]
OUT = os.environ["OUTDIR"]; TP = OUT + "/team_trades.pkl"


def a6(s):
    import surge_follow_parity_2026_12_31 as Q
    return [(s, 1, b, e, r, None) for _, q, b, e, r in Q.one(s) if q == 0]
def a7(j):
    import tier_flip_parity_2027_01_01 as Q
    return [(Q.V.J["syms"][j], 1 if m == "tf_l1" else -1, b, e, r, px) for m, b, e, px, r in Q.one(j)[1]]


def trades():
    import surge_follow_parity_2026_12_31 as Q
    with ProcessPoolExecutor(6) as ex: A = ex.map(a7, range(684), chunksize=8); B = ex.map(a6, Q.T.SYM, chunksize=3); X = {"중기": [y for x in A for y in x], "단기": [y for x in B for y in x]}
    pickle.dump(X, open(TP, "wb")); print({k: len(v) for k, v in X.items()})


def main():
    import json, calendar
    import bundle_money_plan_study_2026_12_31 as G
    X = pickle.load(open(TP, "rb")); u = G.run(np.ones(G.N)); D = [str(d)[:10] for d in G.DAYS]; d0 = calendar.timegm(time.strptime(D[0], "%Y-%m-%d")) // 86400; n = G.N
    P = os.environ["PANEL"]; J = json.load(open(P + ".json")); pan = np.load(P, mmap_mode="r"); ix = {s: i for i, s in enumerate(J["syms"])}
    def legs(V):                                                              # 거래마다 (들어간 날, [날마다 손익 증가분])
        L = []
        for s, sd, b, e, r, px in sorted(V, key=lambda t: t[2]):
            a, z = int(b // 86400) - d0, int(e // 86400) - d0
            if a < 0 or z >= n: continue
            if px is None: h = int(b // 3600) - J["t0"]; px = float(pan[h, ix[s], 0]) if 0 <= h < len(pan) else np.nan
            v = [0.]
            for d in range(a, z): c = float(pan[(d + d0 + 1) * 24 - 1 - J["t0"], ix[s], 3]); m = sd * (c / px - 1); v.append(m if np.isfinite(m) else v[-1])
            v.append(r); L.append((a, z, np.diff(v)))
        return L
    Y = {k: legs(v) for k, v in X.items()}
    def book(L, f, cap=10):
        r = np.zeros(n); op = []; sk = 0
        for a, z, v in L:
            op = [q for q in op if q >= a]
            if len(op) >= cap: sk += 1; continue
            op.append(z); r[a:z + 1] += f * v
        return r, sk
    A = D.index("2021-07-01"); S = D.index("2024-01-01"); E = min(n - 1, D.index("2026-11-16")); mon = np.array([d[:7] for d in D]); T = []
    def st(r, a, b):
        x = r[a:b]; e = np.cumprod(1 + x); dd = 1 - (e / np.maximum.accumulate(np.r_[1, e])[1:]).min(); M = np.array([np.prod(1 + x[mon[a:b] == m]) - 1 for m in np.unique(mon[a:b])]); return e[-1] ** (365 / len(x)) - 1, dd, x.mean() / x.std() * 365 ** .5 if x.std() else 0, M.min(), (M > 0).mean()
    sh = lambda q: f"연 {q[0]*100:+6.1f}% 낙폭 {q[1]*100:4.1f}% 샤프 {q[2]:.2f} 최악 달 {q[3]*100:+.1f}% 이긴 달 {q[4]*100:.0f}%"
    ix0 = lambda V, bad: [t for t in V if t[0] not in bad]
    def top(V, a, k): 
        q = {}
        for s_, _, b, _, r, _ in V:
            if (b >= 1704067200) == a: q[s_] = q.get(s_, 0) + r
        return set(sorted(q, key=q.get)[-k:])
    bad = {k: top(X[k], True, 5) | top(X[k], False, 5) for k in X}; cases = {"기본": X, "건당 1% 더 나쁜 체결": {k: [t[:4] + (t[4] - .01, t[5]) for t in v] for k, v in X.items()}, "건당 2% 더 나쁜 체결": {k: [t[:4] + (t[4] - .02, t[5]) for t in v] for k, v in X.items()}, "기간마다 번 5종목 빼기": {k: ix0(v, bad[k]) for k, v in X.items()}, "MAGMA 없이": {k: ix0(v, {"MAGMAUSDT"}) for k, v in X.items()}}
    print("묶음만", sh(st(u, A, S)), "|", sh(st(u, S, E)))
    for nm, Q in cases.items():
        Z = {k: legs(v) for k, v in Q.items()}
        for f in (.01, .02): r = u + book(Z["단기"], f)[0] + book(Z["중기"], f)[0]; print(f"{nm} · 거래마다 {f*100:.0f}% |", sh(st(r, A, S)), "|", sh(st(r, S, E)))
    half = lambda r: r - np.where(r != 0, r[A:E][r[A:E] != 0].mean() / 2, 0); r = half(u) + half(book(Y["단기"], .02)[0] + book(Y["중기"], .02)[0]); print("과거 수익을 절반으로 깎음 · 2% |", sh(st(r, A, S)), "|", sh(st(r, S, E)))


if __name__ == "__main__": main()
