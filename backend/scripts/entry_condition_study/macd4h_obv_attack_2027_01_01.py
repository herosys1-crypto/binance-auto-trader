"""「10배 이상 · 음수 막대 2봉 커짐 · OBV 되돌림 25% 미만 → SHORT(손절 35 익절 40, 7일)」 깨 보기 (2027-01-01).

고정(돌리기 전 · Claude가 정함). 앞 시험은 5종목 빼기에서 이미 탈락 — 뒤늦은 확인이므로 넘어도 가상 기록 후보까지만.
 ① 한 종목 한 번에 하나만(겹치는 진입 제거)으로 21~23·24~26 다섯 기준  ② 이웃: 배수 5·7·10·15 × OBV 기준 15·20·25·30% × 나가기(손절/익절 35/40·25/40·35/60) 48칸 중 80% 이상이 두 기간 모두 평균 > 0
 ③ 12월 새 자료(앞에서 받은 크게 움직인 44종목) 평균 > 0, MAGMA 빼도 > 0. 셋 다 넘어야 후보. 주문 없음."""
import os, json, sys
import numpy as np
from concurrent.futures import ProcessPoolExecutor
import last_peak_study_2026_12_31 as X
import wait_and_strike_study_2027_01_01 as W
import macd4h_obv_extreme_study_2027_01_01 as M
DEC = os.environ.get("MODE") == "dec"; EX = [(.35, .40), (.25, .40), (.35, .60)]
if DEC: _F = json.load(open(os.environ["OUTDIR"] + "/dec1h_fund.json")); fund = lambda s: (np.array([x[0] for x in _F[s]]), np.array([x[1] for x in _F[s]]))
else: from big_win_short_funding_lib import fund


def sym(j):
    o, h, l, c, q, ok = X.bars4(j, X.J["t0"] * 3600); f = np.where(ok)[0]
    if len(f) < 120: return []
    a0, z0 = f[0], f[-1] + 1; o, h, l, c, q, ok = (x[a0:z0] for x in (o, h, l, c, q, ok)); t = X.J["t0"] * 3600 + np.arange(a0, z0) * 14400
    g = c[np.maximum.accumulate(np.where(np.isfinite(c), np.arange(len(c)), 0))]; o, h, l, c = (np.where(np.isfinite(x), x, g) for x in (o, h, l, c)); q = np.nan_to_num(q); m, s, hs, ob = M.ind(c, q); kf, rf = fund(X.J["syms"][j]); seen = set(); out = []; busy = {}
    for i in range(100 if DEC else 230, len(c) - 1):
        if q[i - 5:i + 1].sum() < 1e7 or not M.flags(m, hs, i)[2] or not ok[i - 48:i + 1].all(): continue
        p = i - 41 + int(np.argmax(h[i - 41:i + 1])); a = max(0, p - 180) + int(np.argmin(l[max(0, p - 180):p + 1])); G = h[p] / l[a]
        if G < 5 or i == p or p in seen: continue
        seen.add(p); mx = ob[a:i + 1].max(); dr = (mx - ob[i]) / max(mx - ob[a], 1e-9); e = o[i + 1]; n1 = min(len(c), i + 43)
        for x, (sl, tp) in enumerate(EX):
            r, k = W.walk(o[:n1], h[:n1], l[:n1], c[:n1], i + 1, e, -1, sl, tp, False); fd = 0.
            if len(kf): u, v = np.searchsorted(kf, [t[i + 1] // 3600 + 1, t[k] // 3600 + 5]); fd = rf[u:v].sum()
            out.append((x, G, dr, 0, int(t[i + 1]), int(t[k]), X.J["syms"][j], r - .002 + fd))
    return out


def one(V):
    b, o = {}, []
    for r in sorted(V, key=lambda r: r[4]):
        if r[4] > b.get(r[6], 0): b[r[6]] = r[5]; o.append(r)
    return o


def main():
    with ProcessPoolExecutor(5) as ex: R = [y for x in ex.map(sym, range(len(X.J["syms"])), chunksize=8) for y in x]
    sel = lambda x, g, d, lo, hi: one([r for r in R if r[0] == x and r[1] >= g and r[2] < d and lo <= r[4] < hi]); P1, P2 = (1609459200, 1704067200), (1704067200, 1796083200 - 7 * 86400)
    if DEC:
        V = sel(0, 10, .25, 1796083200, 9e9); print("12월", len(V), [(r[6], f"{r[7]*100:+.0f}%") for r in V]); 
        for nm, U in (("전체", V), ("MAGMA 빼고", [r for r in V if r[6] != "MAGMAUSDT"])): print(nm, len(U), f"{np.mean([r[7] for r in U])*100:+.2f}%" if U else "없음")
        V = sel(0, 5, .25, 1796083200, 9e9); print("참고 5배 이상", len(V), f"{np.mean([r[7] for r in V])*100:+.2f}%" if V else "", [(r[6], f"{r[7]*100:+.0f}%") for r in V]); return
    for nm, w in (("21~23", P1), ("24~26", P2)): V = sel(0, 10, .25, *w); print(nm, W.show(W.stat(V)), "종목", len({r[6] for r in V}))
    k = 0
    for g in (5, 7, 10, 15):
        for d in (.15, .2, .25, .3):
            z = [[np.mean([r[7] for r in sel(x, g, d, *w)] or [-1]) for w in (P1, P2)] for x in range(3)]; k += sum(min(y) > 0 for y in z); print(g, d, " ".join(f"{a*100:+.1f}/{b*100:+.1f}" for a, b in z), len(sel(0, g, d, *P1)), len(sel(0, g, d, *P2)))
    print("이웃 두 기간 플러스", k, "/ 48")


if __name__ == "__main__": main()
