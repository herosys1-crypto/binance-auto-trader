"""기다렸다 공략 — 폭등 코인의 꼭지점 SHORT · 하락 중 반등 SHORT · 바닥 반등 LONG (2027-01-01 사장님 「이런것을 기다렸다 공략하는 전략이 필요해」).

사전등록(돌리기 전 고정 · 숫자는 Claude가 정함)
 자료 684종목 1시간봉 2021~2026-11. 상태는 마감된 4시간봉으로만, 체결·손절·익절은 1시간봉으로. 폭등 = 7일 저가→7일 최고가 G배 이상(G 2·3), 24시간 거래대금 1천만 USDT 이상.
 자리(지정가는 닿아야 체결 · 체결가 = 지정가, 시가가 이미 넘었으면 지정가로 불리하게)
  T 꼭지점 SHORT  : 고점에서 15% 안 꺾인 상태에서 직전 4시간봉 종가보다 X% 위에 지정가(다음 4시간만 유효, 봉마다 새로) X 15·25·40
  F 반등 실패 뒤 SHORT: 고점 −40% → 30% 반등 → 반등 고점(고점의 80% 아래)에서 −12% 마감 뒤, 그 종가보다 X% 위 지정가 72시간 X 20·35·50
  R 저점 대비 반등 SHORT: 고점 −40% 뒤, 그때까지의 최저가보다 X% 위 지정가(고점의 80% 아래일 때만, 봉마다 새로) X 50·80·120
  L 바닥 LONG     : 고점에서 D% 넘게 빠진 뒤(D 50·65) 4시간봉이 ① 앞 봉 고가 위로 마감(H) ② 최저가 +20% 위로 처음 마감(B) → 다음 봉 시가
 비교: X=0(기다리지 않고 상태가 되자마자 진입). 고르기에는 넣지 않는다.
 나가기 손절/익절 % : 20/20 · 20/40 · 35/20 · 35/40, 72시간 뒤 청산. 같은 봉에 둘 다면 손절, 체결된 봉은 손절만 본다.
 비용 왕복 0.2% + 실제 펀딩. 종목당 한 번에 하나, 같은 고점에서는 자리마다 한 번(T 는 청산 뒤 다시 가능).
 고르기 2021~2023: 자리마다 40건 이상 · 평균 > 0 중 날짜 묶음 90% 하한이 가장 큰 칸 하나. 확인 2024~2026-11.
 쓸 만함 = 확인에서 ① 평균 > 0, 날짜 묶음 90% 하한 > 0 ② 가장 좋은 5일을 빼도 > 0 ③ 가장 좋은 5종목을 빼도 > 0 ④ 10종목까지 10%씩 계좌 낙폭 40% 이하 ⑤ 40건 이상.
주문 없음 · 연구 전용."""
import os, json, sys, pickle
import numpy as np
from concurrent.futures import ProcessPoolExecutor
from big_win_short_funding_lib import fund
P = os.environ["PANEL"]; J = json.load(open(P + ".json")); T0 = J["t0"] * 3600; H = 3600
EX = [(.20, .20), (.20, .40), (.35, .20), (.35, .40)]; COST = .002; HOLD = 72
GS = (2, 3)
XS = dict(T=(0, .15, .25, .40), F=(0, .20, .35, .50), R=(0, .50, .80, 1.20))


def walk(o, h, l, c, i, e, side, sl, tp, fillbar):
    """i 봉에서 e 로 진입. 돌려줌 (수익률, 나간 봉)"""
    st, tg = e * (1 + sl) if side < 0 else e * (1 - sl), e * (1 - tp) if side < 0 else e * (1 + tp); end = min(len(c) - 1, i + HOLD)
    for k in range(i, end + 1):
        if not np.isfinite(c[k]): continue
        op = e if k == i else o[k]
        if (h[k] >= st) if side < 0 else (l[k] <= st): x = max(st, op) if side < 0 else min(st, op); return side * (x / e - 1), k
        if not (k == i and fillbar) and ((l[k] <= tg) if side < 0 else (h[k] >= tg)): return side * (tg / e - 1), k
    k = end
    while k > i and not np.isfinite(c[k]): k -= 1
    return side * (c[k] / e - 1), k


def sym(j):
    x = np.asarray(np.load(P, mmap_mode="r")[:, j], "f8"); f = np.where(np.isfinite(x[:, 3]))[0]
    if len(f) < 500: return []
    a0 = f[0] // 4 * 4 + 4; x = x[a0:(f[-1] + 1)]; n4 = len(x) // 4; x = x[:n4 * 4]; o, h, l, c, q = x.T; t = T0 + (a0 + np.arange(len(x))) * H
    y = x.reshape(-1, 4, 5); ok = np.isfinite(y[:, :, 3]).all(1); hh, ll, cc, qq = np.nanmax(np.where(np.isfinite(y[:, :, 1]), y[:, :, 1], -np.inf), 1), np.nanmin(np.where(np.isfinite(y[:, :, 2]), y[:, :, 2], np.inf), 1), y[:, 3, 3], np.nan_to_num(y[:, :, 4]).sum(1)
    cand = [i for i in range(60, n4 - 1) if ok[i - 48:i + 1].all() and qq[i - 5:i + 1].sum() >= 1e7 and hh[i - 42:i + 1].max() >= 2 * ll[max(0, i - 84):i + 1].min()]
    if not cand: return []
    out = []; busy = {}; once = set(); kf, rf = fund(J["syms"][j])
    def put(z, G, X, i1, e, side, fillbar, key):
        for m, (sl, tp) in enumerate(EX):
            b = (z, G, X, m)
            if busy.get(b, -1) >= i1 or (key is not None and (b, key) in once): continue
            r, k = walk(o, h, l, c, i1, e, side, sl, tp, fillbar); busy[b] = k; once.add((b, key)); fd = 0.
            if len(kf): u, v = np.searchsorted(kf, [t[i1] // 3600 + 1, t[k] // 3600 + 1]); fd = -side * rf[u:v].sum()
            out.append((z, G, X, m, int(t[i1]), int(t[k]), J["syms"][j], r - COST + fd))
    def limit(z, G, X, b0, b1, px, key):
        for k in range(b0, min(b1, len(c))):
            if np.isfinite(h[k]) and h[k] >= px: put(z, G, X, k, px, -1, True, key); return True
        return False
    fails = {}
    for i in cand:
        s = i - 42; p = s + int(np.argmax(hh[s:i + 1])); a = max(0, p - 42) + int(np.argmin(ll[max(0, p - 42):p + 1])); g = hh[p] / ll[a]; n1 = (i + 1) * 4
        if g < 2 or not np.isfinite(o[n1]): continue
        Gs = [G for G in GS if g >= G]
        if cc[i] >= .85 * hh[p]:
            for G in Gs:
                for X in XS["T"]:
                    if X: limit("T", G, X, n1, n1 + 4, cc[i] * (1 + X), None)
                    else: put("T", G, 0, n1, o[n1], -1, False, p)
        if i == p: continue
        k = p + 1 + int(np.argmin(ll[p + 1:i + 1])); lo = ll[k]
        if lo < .6 * hh[p]:
            for G in Gs:
                for X in XS["R"]:
                    px = lo * (1 + X)
                    if X == 0: put("R", G, 0, n1, o[n1], -1, False, p)
                    elif cc[i] < px < .8 * hh[p]: limit("R", G, X, n1, n1 + 4, px, p)
            if i > k:
                top = hh[k + 1:i + 1].max()
                if 1.3 * lo < top < .8 * hh[p] and cc[i] < .88 * top and p not in fails:
                    fails[p] = 1
                    for G in Gs:
                        for X in XS["F"]:
                            if X: limit("F", G, X, n1, n1 + 72, cc[i] * (1 + X), p)
                            else: put("F", G, 0, n1, o[n1], -1, False, p)
        for D in (.5, .65):
            if lo < (1 - D) * hh[p] and i > k - 1:
                for G in Gs:
                    if cc[i] > hh[i - 1]: put("L", G, f"D{int(D*100)}H", n1, o[n1], 1, False, p)
                    if cc[i] > 1.2 * lo: put("L", G, f"D{int(D*100)}B", n1, o[n1], 1, False, p)
                    if D: put("L", G, f"D{int(D*100)}0", n1, o[n1], 1, False, p)
    return out


RNG = np.random.default_rng(1)
def low(r, d):
    u, z = np.unique(d, return_inverse=True); A, B = np.bincount(z, r), np.bincount(z); ix = RNG.integers(0, len(u), (2000, len(u))); return np.quantile(A[ix].sum(1) / B[ix].sum(1), .1)
def account(X, slots=10):
    eq = pk = 1.; dd = 0.; op = []
    for x in sorted(X, key=lambda x: x[4]):
        for y in sorted([y for y in op if y[5] <= x[4]], key=lambda y: y[5]): eq += y[8] * y[7]; pk = max(pk, eq); dd = max(dd, 1 - eq / pk); op.remove(y)
        if len(op) < slots and eq > 0: op.append(x + (eq / slots,))
    for y in sorted(op, key=lambda y: y[5]): eq += y[8] * y[7]; pk = max(pk, eq); dd = max(dd, 1 - eq / pk)
    yr = (max(x[5] for x in X) - min(x[4] for x in X)) / 31557600; return (max(eq, 1e-9) ** (1 / max(yr, .5)) - 1), dd
def stat(X):
    r = np.array([x[7] for x in X]); d = np.array([x[4] // 86400 for x in X]); s = np.array([x[6] for x in X])
    def drop(v):
        u, z = np.unique(v, return_inverse=True); b = np.argsort(np.bincount(z, r))[-5:]; m = ~np.isin(z, b); return r[m].mean() if m.any() else -1
    cg, dd = account(X); return dict(n=len(r), win=(r > 0).mean(), m=r.mean(), lo=low(r, d), d5=drop(d), s5=drop(s), cagr=cg, dd=dd)
def show(q): return f"{q['n']:5d}건 승률 {q['win']*100:3.0f}% 평균 {q['m']*100:+6.2f}% 하한 {q['lo']*100:+6.2f} 5일빼면 {q['d5']*100:+6.2f} 5종목빼면 {q['s5']*100:+6.2f} 계좌 연 {q['cagr']*100:+5.0f}% 낙폭 {q['dd']*100:3.0f}%"


def main():
    f = os.environ["OUTDIR"] + "/wait_strike.pkl"
    if "run" in sys.argv:
        with ProcessPoolExecutor(6) as ex: R = [y for x in ex.map(sym, range(len(J["syms"])), chunksize=8) for y in x]
        pickle.dump(R, open(f, "wb"))
    R = pickle.load(open(f, "rb")); S1 = 1704067200; B = {}
    for x in R:
        if 1609459200 <= x[4] < 1796083200 - 4 * 86400: B.setdefault(x[:4], ([], []))[x[4] >= S1].append(x)
    for z, nm in (("T", "꼭지점 SHORT"), ("F", "반등 실패 뒤 SHORT"), ("R", "저점 대비 반등 SHORT"), ("L", "바닥 LONG")):
        print(f"== {nm}"); base = lambda k: k[2] == 0 or str(k[2]).endswith("0") and z == "L"
        Q = [(k, stat(v[0])) for k, v in B.items() if k[0] == z and not base(k) and len(v[0]) >= 40]; Q = [q for q in Q if q[1]["m"] > 0]; Q.sort(key=lambda q: -q[1]["lo"])
        if Q:
            k, q = Q[0]; print("  고름", k[1:3], EX[k[3]]); print("   21~23", show(q)); v = B[k][1]
            if len(v) >= 8:
                w = stat(v); print("   24~26", show(w)); print("   해마다", {y: f"{np.mean([x[7] for x in v if 1970 + x[4] / 31556952 // 1 == y])*100:+.2f}" for y in (2024, 2025, 2026)}, "판정", "통과" if min(w["m"], w["lo"], w["d5"], w["s5"]) > 0 and w["dd"] <= .4 and w["n"] >= 40 else "탈락")
        else: print("  고를 칸 없음")
        print("  모든 칸(24~26 · 뒤 두 숫자 = 21~23 평균·건수)")
        for k in sorted((k for k in B if k[0] == z), key=lambda k: (k[1], str(k[2]), k[3])):
            a, v = B[k]
            if len(v) >= 8: r = np.array([x[7] for x in v]); print(f"   {k[1]}배 {str(k[2]):5s} 손절{EX[k[3]][0]*100:.0f}/익절{EX[k[3]][1]*100:.0f} {len(v):5d}건 승률 {(r>0).mean()*100:3.0f}% 평균 {r.mean()*100:+6.2f}% | {np.mean([x[7] for x in a])*100 if a else 0:+6.2f}% {len(a)}")


if __name__ == "__main__": main()
