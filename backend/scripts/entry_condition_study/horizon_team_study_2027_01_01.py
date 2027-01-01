"""기간별로 통과한 전략을 한 계좌에 묶으면 나아지나 (2027-01-01 사장님 「단기 중기 장기 초장기 … 여유롭게 투자」).

사전등록(돌리기 전 고정 · 숫자는 Claude가 정함). horizon_movers_study 의 새 신호는 모두 탈락 → 이미 통과한 것만 쓴다.
 단기 = Fix 606 극단 급등 LONG(최대 48시간) · 중기 = Fix 607 일반·극단·초극단 SHORT + LONG 뒤집기(최대 7일) · 장기·초장기 = Fix 603 8개 로직 묶음(하루 한 번, 1배 고정).
 한 계좌, UTC 0시마다 시가 평가. 단기·중기는 거래 하나에 계좌의 f% (단기 0·2·4, 중기 0·2·4·6), 각각 동시 최대 10개. 묶음은 늘 1배.
 고르기 2021-07~2023: 연 수익÷최대 낙폭 1등(12칸). 확인 2024-01~2026-11-16: 묶음만보다 샤프가 높고 낙폭이 20% 이하이며 달 손실 최악이 −10% 안이면 「함께 쓸 만함」.
 같이 보고: 세 부품의 월 수익 상관, 해마다, 이긴 달. 주문 없음."""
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
    for k in Y: print(k, "거래", len(Y[k]), "단독 4%씩 |", sh(st(book(Y[k], .04)[0], A, S)), "|", sh(st(book(Y[k], .04)[0], S, E)), "못 탄 것", book(Y[k], .04)[1])
    for fs in (0, .02, .04):
        for fm in (0, .02, .04, .06): r = u + book(Y["단기"], fs)[0] + book(Y["중기"], fm)[0]; a, b = st(r, A, S), st(r, S, E); T.append((a[0] / a[1], fs, fm, a, b, r)); print(f"단기 {fs*100:.0f}% 중기 {fm*100:.0f}% |", sh(a), "|", sh(b))
    w = max(T, key=lambda t: t[0]); b0 = T[0][4]; ok = w[4][2] > b0[2] and w[4][1] <= .2 and w[4][3] > -.1; print("★ 고름 단기", w[1], "중기", w[2], "확인", sh(w[4]), "| 묶음만", sh(b0), "→", "함께 쓸 만함" if ok else "묶음만 못함")
    m = np.unique(mon[A:E]); g = lambda r: np.array([r[(mon == k)].sum() for k in m]); print("월 수익 상관 단기·중기·묶음\n", np.corrcoef([g(book(Y["단기"], .04)[0]), g(book(Y["중기"], .04)[0]), g(u)]).round(2))
    for nm, r in (("고른 칸", w[5]), ("묶음만", u)): print(nm, "해마다", {y: round((np.prod(1 + r[max(A, i0):i1]) - 1) * 100, 1) for y in range(2021, 2027) for i0, i1 in [(min(i for i, d in enumerate(D) if d[:4] == str(y)), 1 + max(i for i, d in enumerate(D[:E]) if d[:4] == str(y)))]})


if __name__ == "__main__": trades() if "trades" in sys.argv else main()
