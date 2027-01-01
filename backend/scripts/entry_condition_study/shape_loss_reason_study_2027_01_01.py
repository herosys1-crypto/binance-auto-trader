"""Fix 609 차트 모양 2개 LONG 이 지는 이유 (2027-01-01 사장님 「지는 이유는 찾아줘」).

사전등록(돌리기 전 고정 · 숫자는 Claude가 정함). 거래 = chart_shapes_attack 의 「기준」(Fix 609 와 같은 거래)과 같은 범위 무작위 LONG.
 A 해부: 진 거래 중 한때 +5/+10% 였던 비율, 보유 중 비트코인이 내린 비율, 이김 비율을 무작위와 비교, 가장 크게 번 10% 를 빼면 평균이 얼마인가.
 B 원인 12가지(모두 진입 전 값): 2021~23 에서 셋으로 나눠 평균이 가장 나쁜 칸을 고른다 → 2024~26 에서 그 칸이 나머지보다 나쁘고 차이의 주 묶음 90% 하한>0 이면 「확인된 이유」.
 C 청산 6가지: 2021~23 과 2024~26 둘 다 평균이 기준보다 높고 24~26 의 짝 차이 90% 하한>0 이면 「도움」. 같은 봉에서는 손절이 먼저, 갭이면 시가로 나간다.
 12×2+6×2=36가지를 보므로 우연히 3~4개는 걸릴 수 있다. 여기서 찾은 것은 Fix 609 규칙에 넣지 않는다(바꾸면 새 mode). 주문 없음."""
import os, sys
import numpy as np
from concurrent.futures import ProcessPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import chart_shapes_attack_2027_01_01 as V
P, J, T0, fund = V.P, V.J, V.T0, V.fund
BT = J["syms"].index("BTCUSDT"); HZ = {1: 72, 2: 24}
FE = ["배수", "7일고점대비%", "4시간등락%", "24시간등락%", "72시간등락%", "시간당변동폭%", "거래대금/7일평균", "펀딩비%", "BTC 24시간%", "BTC 30일%", "상장일수", "RSI14(1시간)"]
EX = ["손절10", "손절20", "+10뒤본전", "추적15", "익절10", "익절20"]


def ema_rsi(c, n=14):
    d = np.diff(c); a = 1 / n; u = v = 0.
    for x in d: u += a * (max(x, 0) - u); v += a * (max(-x, 0) - v)
    return 100 * u / (u + v) if u + v else 50.


def leave(o, h, l, c, kind):
    p = o[0]; pk = p; sl = {0: .9 * p, 1: .8 * p, 3: .85 * p}.get(kind, 0.); tp = {4: 1.1 * p, 5: 1.2 * p}.get(kind, np.inf)
    for i in range(len(c)):
        if l[i] <= sl: return min(o[i], sl), i
        if h[i] >= tp: return max(o[i], tp), i
        pk = max(pk, h[i])
        if kind == 2 and pk >= 1.1 * p: sl = p
        if kind == 3: sl = max(sl, .85 * pk)
    return c[-1], len(c) - 1


def job(j):
    R = [r for r in V.job(j) if r[0] in (1, 2) and r[1] in (0, 99)]
    if not R: return []
    A = np.load(P, mmap_mode="r"); x = np.asarray(A[:, j], "f8"); b = np.asarray(A[:, BT, 3], "f8"); first = np.where(np.isfinite(x[:, 3]))[0][0]; ok = np.isfinite(x[:, 3])
    c = x[np.maximum.accumulate(np.where(ok, np.arange(len(x)), first)), 3]; o, h, l = (np.where(ok, x[:, k], c) for k in range(3)); q = np.nan_to_num(x[:, 4]); kf, rf = fund(J["syms"][j]); out = []
    for pid, k, _, t, r, *_ in R:
        e = t // 3600 - T0; z = e + HZ[pid]
        if z > len(c) or e < 720: continue
        p = o[e]; i = e - 1; ix = np.searchsorted(kf, t // 3600) if len(kf) else 0; g = lambda a, n: (a[i] / a[i - n] - 1) * 100
        fe = [h[e - 168:e].max() / l[e - 720:e].min(), (c[i] / h[e - 168:e].max() - 1) * 100, g(c, 4), g(c, 24), g(c, 72), ((h[e - 24:e] - l[e - 24:e]) / c[e - 24:e]).mean() * 100, q[e - 24:e].sum() / max(q[e - 168:e].sum() / 7, 1), rf[ix - 1] * 100 if ix else 0., g(b, 24), g(b, 720), (e - first) / 24, ema_rsi(c[e - 200:e])]
        ex = []
        for n in range(6):
            px, m = leave(o[e:z], h[e:z], l[e:z], c[e:z], n); u, w = np.searchsorted(kf, [e + T0 + 1, e + T0 + m + 1]) if len(kf) else (0, 0); ex.append((px / p - 1) - .002 - (rf[u:w].sum() if len(kf) else 0))
        out.append([pid, k, j, t, r * 100, (h[e:z].max() / p - 1) * 100, (l[e:z].min() / p - 1) * 100, (b[z - 1] / b[e - 1] - 1) * 100] + fe + [v * 100 for v in ex])
    return out


def main():
    F = os.environ["OUTDIR"] + "/shape_loss.npy"
    if not os.path.exists(F):
        with ProcessPoolExecutor(5) as ex: np.save(F, np.array([y for x in ex.map(job, range(len(J["syms"])), chunksize=4) for y in x], "f8"))
    R = np.load(F); R = R[(R[:, 3] >= 1609459200) & (R[:, 3] < 1796083200)]; sp = 1704067200; rng = np.random.default_rng(11)
    for pid, nm in ((1, "4시간 지지선에서 튐(72시간)"), (2, "1시간 상승 삼각형 위로 깸(24시간)")):
        X = R[(R[:, 0] == pid) & (R[:, 1] == 0)]; W = R[(R[:, 0] == pid) & (R[:, 1] == 99)]; a, b = X[X[:, 3] < sp], X[X[:, 3] >= sp]; print("\n##", nm)
        for lb, Y in (("21~23", a), ("24~26", b), ("무작위 24~26", W[W[:, 3] >= sp])):
            r = Y[:, 4]; L = Y[r <= 0]; G = Y[r > 0]; s = np.sort(r)[::-1]; n = len(r) // 10
            print(f" A {lb} {len(r)}건 평균 {r.mean():+.2f} 가운데 {np.median(r):+.2f} 이김 {np.mean(r>0)*100:.0f}% | 이길 때 {G[:,4].mean():+.1f} 질 때 {L[:,4].mean():+.1f} | 상위10% 빼면 {s[n:].mean():+.2f} | 진 거래: 한때+5 {np.mean(L[:,5]>=5)*100:.0f}% +10 {np.mean(L[:,5]>=10)*100:.0f}% BTC하락중 {np.mean(L[:,7]<0)*100:.0f}%(이긴 거래 {np.mean(G[:,7]<0)*100:.0f}%)")
            for q, m in (("BTC 오름", Y[:, 7] >= 0), ("BTC 내림", Y[:, 7] < 0)): print(f"     보유 중 {q}: {m.sum()}건 평균 {r[m].mean():+.2f} 이김 {np.mean(r[m]>0)*100:.0f}%")
        for i, f in enumerate(FE):
            cut = np.quantile(a[:, 8 + i], [1 / 3, 2 / 3]); ga, gb = (np.searchsorted(cut, Y[:, 8 + i], "right") for Y in (a, b)); w = int(np.argmin([a[ga == k, 4].mean() for k in range(3)])); m = gb == w
            if m.sum() < 20 or (~m).sum() < 20: print(f" B {f}: 표본 부족"); continue
            d = b[~m, 4].mean() - b[m, 4].mean(); lo = V.boot(b[~m, 4], b[~m, 3], rng, b[m, 4], b[m, 3])
            print(f" B {'★확인' if lo > 0 else '     '} {f:12s} 나쁜 칸 {('낮음','중간','높음')[w]} (경계 {cut[0]:.2f}/{cut[1]:.2f}) | 21~23 {' '.join(f'{a[ga==k,4].mean():+.1f}' for k in range(3))} | 24~26 {' '.join(f'{b[gb==k,4].mean():+.1f}({np.mean(b[gb==k,4]>0)*100:.0f}%)' if (gb==k).any() else '-' for k in range(3))} | 차이 {d:+.2f} 하한 {lo:+.2f}")
        for i, f in enumerate(EX):
            da, db = a[:, 20 + i] - a[:, 4], b[:, 20 + i] - b[:, 4]; lo = V.boot(db, b[:, 3], rng); print(f" C {'★도움' if da.mean()>0 and lo>0 else '     '} {f:8s} 21~23 {a[:,20+i].mean():+.2f} | 24~26 {b[:,20+i].mean():+.2f} 이김 {np.mean(b[:,20+i]>0)*100:.0f}% 최악5% {np.quantile(b[:,20+i],.05):+.1f} (기준 {b[:,4].mean():+.2f}, {np.quantile(b[:,4],.05):+.1f}) 차이 {db.mean():+.2f} 하한 {lo:+.2f}")


if __name__ == "__main__": main()
