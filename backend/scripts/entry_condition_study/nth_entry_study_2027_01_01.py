"""셋째도 아니면 넷째·다섯째 (2027-01-01 사장님 「3번째도 아니면 4번 5번째를 생각해서 투자하는 방법도 가능성을 모두 찾아줘」).

사전등록(돌리기 전 고정 · 숫자는 Claude가 정함). 신호·차례·비용은 third_entry_study 그대로(그 시험에서 4~6번째 한 가지 청산의 평균은 이미 봤다). 
 A 같은 방향: 4번째 · 5번째 · 6번째 이상에 진짜 금액. 방향2×봉2×탐색 손절2×차례3×청산6 = 144칸.
 B 반대 방향: N번째(1·2·3·4·5이상)가 손절된 다음 봉에 반대로. 손절 15/25 × 익절 20/40/100, 최대 14일 = 방향2×봉2×2×5×6 = 240칸.
 칸이 384개라 더 엄하게: 고르기 21~23 = 40건↑·평균>0·90% 하한>0. 확인 24~26 = 평균>0·**95%** 하한>0·5주 빼도>0·5종목 빼도>0·**다른 봉(1h↔4h)의 같은 칸도 두 기간 평균>0**.
 C 금액 방식(탐색 손절·익절 20% 그대로, 다섯째까지): 같은 금액 100 · 100·300·1,200·2,400·2,400 · 두 배씩(100~1,600) · 셋째부터만 · 넷째부터만 · 다섯째만 · 거꾸로 줄이기(400·200·100·0·0). 두 기간 모두 이익이고 한 해 이익이 최대 낙폭의 절반 이상이면 후보. 주문 없음."""
import os, sys
import numpy as np
from concurrent.futures import ProcessPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import third_entry_study_2027_01_01 as M
SP = 1704067200


def st(X, col, rng):
    X = X[np.isfinite(X[:, col])]
    if len(X) < 20: return None
    r = X[:, col]; u, z = np.unique(X[:, 5] // 604800, return_inverse=True); A, N = np.bincount(z, r), np.bincount(z); ix = rng.integers(0, len(u), (2000, len(u))); q = A[ix].sum(1) / N[ix].sum(1); y = np.unique(X[:, 4], return_inverse=True)[1]; B = np.bincount(y, r)
    d = lambda z, A: r[~np.isin(z, np.argsort(-A)[:5])].mean() if len(A) > 5 else -9.
    return len(r), r.mean(), np.quantile(q, .1), np.quantile(q, .05), d(z, A), d(y, B), np.mean(r > 0) * 100


def main():
    with ProcessPoolExecutor(6) as ex: R = np.array([y for x in ex.map(M.job, range(len(M.J["syms"])), chunksize=4) for y in x], "f8")
    R = R[(R[:, 5] >= 1609459200) & (R[:, 5] < 1796083200)]; rng = np.random.default_rng(9); T = {}
    K = {"A": ((4, 4), (5, 5), (6, 99)), "B": ((1, 1), (2, 2), (3, 3), (4, 4), (5, 99))}
    for s in (-1, 1):
        for tf in (1, 4):
            for si in (0, 1):
                X = R[(R[:, 0] == s) & (R[:, 1] == tf) & (R[:, 2] == si)]; a, b = X[X[:, 5] < SP], X[X[:, 5] >= SP]
                for w, ks in K.items():
                    for lo, hi in ks:
                        for c in range(6): f = lambda Y: st(Y[(Y[:, 3] >= lo) & (Y[:, 3] <= hi)], (9 if w == "A" else 15) + c, rng); T[w, s, tf, si, lo, c] = f(a), f(b)
    fm = lambda q: f"{q[0]:4d}건 {q[1]:+5.1f} 90%{q[2]:+5.1f} 95%{q[3]:+5.1f} 5주{q[4]:+5.1f} 5종목{q[5]:+5.1f} 이김{q[6]:.0f}%"
    for w in "AB":
        n = p = ok = bp = 0; print("\n##", "A 같은 방향" if w == "A" else "B 손절되면 반대로")
        for s in (-1, 1):
            for lo, hi in K[w]:
                g = [T[w, s, tf, si, lo, c] for tf in (1, 4) for si in (0, 1) for c in range(6)]; g = [x for x in g if x[0] and x[1]]
                if g: d = -s if w == "B" else s; print(f"  {'SHORT' if s<0 else 'LONG'} 신호 {lo}번째{'↑' if hi==99 else ''} → {'SHORT' if d<0 else 'LONG'}: 칸 {len(g)} 평균의 평균 21~23 {np.mean([x[0][1] for x in g]):+.1f} / 24~26 {np.mean([x[1][1] for x in g]):+.1f} · 두 기간 다 이익인 칸 {sum(x[0][1]>0 and x[1][1]>0 for x in g)}")
        for k, (a, b) in T.items():
            if k[0] != w or not a or not b or a[0] < 40: continue
            n += 1; bp += a[1] > 0 and b[1] > 0
            if not (a[1] > 0 and a[2] > 0): continue
            p += 1; o = T[w, k[1], 5 - k[2], k[3], k[4], k[5]]; nb = all(o) and o[0][1] > 0 and o[1][1] > 0; good = b[1] > 0 and min(b[3:6]) > 0 and nb; ok += good
            if good or b[1] > 0: sl, tp = (M.MAIN if w == "A" else M.FLIP)[k[5]]; print(f"  {'★통과' if good else '고름 '} {'SHORT' if k[1]<0 else 'LONG'} 신호 {k[2]}h 탐색{M.SC[k[3]]*100:.0f} {k[4]}번째 손절{sl*100:.0f} 익절{tp*100:.0f} | {fm(a)} | {fm(b)} | 다른 봉 {'됨' if nb else '안 됨'}")
        print(f"  볼 수 있는 칸 {n} · 두 기간 다 이익 {bp} · 고름 {p} · 통과 {ok}")
    print("\n## C 금액 방식 (한 해 이익 / 최대 낙폭, USDT)"); PL = {"같은 금액": (1, 1, 1, 1, 1), "1·3·12·24·24": (1, 3, 12, 24, 24), "두 배씩": (1, 2, 4, 8, 16), "셋째부터": (0, 0, 1, 1, 1), "넷째부터": (0, 0, 0, 1, 1), "다섯째만": (0, 0, 0, 0, 1), "줄이기": (4, 2, 1, 0, 0)}
    for s in (-1, 1):
        for tf in (1, 4):
            for si in (0, 1):
                X = R[(R[:, 0] == s) & (R[:, 1] == tf) & (R[:, 2] == si) & (R[:, 3] <= 5)]; X = X[np.argsort(X[:, 5])]; L = []
                for nm, z in PL.items():
                    v = []
                    for Y in (X[X[:, 5] < SP], X[X[:, 5] >= SP]): e = np.cumsum(np.array(z)[Y[:, 3].astype(int) - 1] * Y[:, 6]); v.append((e[-1] / ((Y[-1, 5] - Y[0, 5]) / 31557600), np.max(np.maximum.accumulate(np.r_[0, e])[1:] - e)))
                    L.append(f"{'★' if all(y > 0 and y >= d / 2 for y, d in v) else ''}{nm} " + " | ".join(f"{y:+,.0f}/{d:,.0f}" for y, d in v))
                print(f" {'SHORT' if s<0 else 'LONG'} {tf}h 탐색{M.SC[si]*100:.0f}: " + "  ·  ".join(L))


if __name__ == "__main__": main()
