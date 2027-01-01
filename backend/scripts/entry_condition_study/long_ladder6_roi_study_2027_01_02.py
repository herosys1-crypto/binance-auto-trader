"""1배 LONG 6단계 — 진입한 전체가 −90% 일 때마다 다음 단계 (2027-01-02 사장님 「단계별로 1단계 진입후 -90%에 2단계 그리고 진입한게 전체 -90%면 3단계 이런식이야」).

사전등록(돌리기 전 고정 · 금액과 −90% 는 사장님, 나머지는 Claude가 정함). 주문 없음. 1,000→2,000→3,000→4,000→10,000→20,000 USDT, 1배, 손절·기한 없음, 비용 0.2%+펀딩.
 다음 단계 = 지금 평균가에서 −90%(말씀 그대로) · 견주기 −70 · −50 · −30%. 단계를 살 때마다 평균가를 새로 셈. 익절 = 평균가 +10·20·50·100% 에 모두. 신호 4 × 4 × 4 = 64칸.
 물린 것은 마지막 값으로 센다. 나머지 규칙·고르기·확인 기준은 long_ladder6_hold_study 와 같다. 말씀하신 −90% 칸과 통과(없으면 고른 것 가운데 확인 평균이 나은 3칸)의 단계별 도달 비율·계좌(40만 USDT, 동시 10순환)를 적는다."""
import os, sys, itertools
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import long_ladder6_hold_study_2027_01_02 as Y
from concurrent.futures import ProcessPoolExecutor
SZ, SIG, SP, C = Y.SZ, Y.SIG, Y.SP, Y.C; Y.G = G = [(-1, a, b, Y.BIG) for a, b in itertools.product((.9, .7, .5, .3), (.1, .2, .5, 1.))]


def cycle(o, h, l, c, mn, mx, d, g, tp):
    n = len(c); fill = [(0, o[0], SZ[0])]; i = 0; qty = SZ[0] / o[0]; amt = SZ[0]; k = 1
    while True:
        lv = amt / qty * (1 - g); nx = n if k >= len(SZ) else int(np.searchsorted(-mn, -lv)); w = h[i + 1:nx] >= amt / qty * (1 + tp)      # 단계 값은 늘 앞 단계보다 낮다
        if w.size and w[m := int(np.argmax(w))]: return fill, i + 1 + m, amt / qty * (1 + tp), True
        if nx >= n: return fill, n - 1, c[-1], False
        while k < len(SZ) and l[nx] <= lv: px = min(lv, o[nx]) if nx else lv; fill.append((nx, px, SZ[k])); qty += SZ[k] / px; amt += SZ[k]; k += 1; lv = amt / qty * (1 - g)
        i = nx


Y.cycle = cycle
nm = lambda s, m: f"{SIG[s]} 전체 −{G[m][1]*100:.0f}%마다 익절{G[m][2]*100:.0f}"


def main():
    n = range(len(Y.J["syms"]))
    with ProcessPoolExecutor(4) as ex: R = np.array([y for x in ex.map(Y.job, n, chunksize=4) for y in x], "f8")
    R = R[(R[:, 3] >= 1609459200) & (R[:, 3] < 1796083200)]; rng = np.random.default_rng(10); rows = []; drop = lambda X, key: (lambda z, r: r[~np.isin(z, np.argsort(-np.bincount(z, r))[:5])].mean())(np.unique(key, return_inverse=True)[1], X[:, 5])
    for s in range(4):
        for m in range(len(G)):
            X = R[(R[:, 0] == s) & (R[:, 1] == m)]; a, b = X[X[:, 3] < SP], X[X[:, 3] >= SP]; z = R[(R[:, 0] == 4) & (R[:, 1] == m) & (R[:, 3] >= SP)]
            if len(a) < 30 or len(b) < 30: continue
            la = C.boot(a[:, 5], a[:, 3], rng); lb = C.boot(b[:, 5], b[:, 3], rng, p=.05); df = C.boot(b[:, 5], b[:, 3], rng, z[:, 5], z[:, 3]); hurt = (b[:, 5].sum() + 3 * b[:, 5].min()) / (len(b) + 3); w5, c5 = drop(b, b[:, 3] // 604800), drop(b, b[:, 2]); pk = a[:, 5].mean() > 0 and la > 0; ok = pk and min(b[:, 5].mean(), lb, w5, c5, df, hurt) > 0
            rows.append((ok, pk, b[:, 5].mean(), s, m, f"{'★통과' if ok else '고름 ' if pk else '     '} {nm(s,m):26s} | {len(a)} {a[:,5].mean():+,.0f} 하한{la:+,.0f} | {len(b)} {b[:,5].mean():+,.0f} 95%{lb:+,.0f} 5주{w5:+,.0f} 5종목{c5:+,.0f} 무작위차{df:+,.0f} 이김{np.mean(b[:,5]>0)*100:.0f}% 최악{b[:,5].min():+,.0f} 단계↑2~6 {'/'.join(f'{np.mean(b[:,6]>=q)*100:.0f}' for q in range(2,7))}% 못나옴{np.mean(b[:,8]==0)*100:.0f}% 보유{np.median(b[:,9]):.0f}·{np.quantile(b[:,9],.9):.0f}일"))
    print("칸", len(rows), "고름", sum(r[1] for r in rows), "통과", sum(r[0] for r in rows)); print("\n".join(r[5] for r in sorted(rows, key=lambda r: (r[4] // 4, r[3], r[4]))))
    K = [(r[3], r[4]) for r in rows if G[r[4]][1] == .9 and G[r[4]][2] == .5] + [(r[3], r[4]) for r in sorted(rows, key=lambda r: (-int(r[0]), -int(r[1]), -r[2])) if r[1]][:3]; pan = np.load(Y.Z.P, mmap_mode="r")
    with ProcessPoolExecutor(4) as ex: L = [y for x in ex.map(Y.job, n, [K] * len(n), chunksize=4) for y in x]
    for k in dict.fromkeys(K): X = [r for r in L if r[:2] == k]; X = list(dict.fromkeys((*r[:7], tuple(r[7]), r[8]) for r in X)); print(" ", nm(*k), "→ 21~23", Y.acct([r for r in X if r[4] < SP], 1625097600, SP, pan), "| 24~26", Y.acct([r for r in X if r[4] >= SP], SP, 1796083200, pan))


if __name__ == "__main__": main()
