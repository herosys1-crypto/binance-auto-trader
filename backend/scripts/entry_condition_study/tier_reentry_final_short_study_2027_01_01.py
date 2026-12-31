"""단계 올리며 짧게 SHORT + 마지막 반등 실패 SHORT (2027-01-01 사장님 「일반으로 가정해서 1.08 정도에 숏을 들어가서 실패하면 극단으로 생각해서 손절하고
4,01 정도에 다시 진입해서 익절 또는 손절하고 극단으로 가정하고 6.1 정도에 진입하고 손절 또는 익절 하고 다시 하락하는 시점에서 하락하지 않고 반응한 시점에 숏 … 마지막에 숏으로 큰수익을 내는거야」).

사전등록(돌리기 전 고정). 배수 3·10·20 은 사장님, 나머지는 Claude가 정함. 684종목 1시간봉 2021~2026-11.
 배수 = 7일 최고가 ÷ 그 고점 앞 30일 최저가. 24시간 거래대금 1천만 USDT 이상.
 1·2·3 단계 = 배수 3·10·20 이상에서 7일 새 최고가가 난 뒤 TF 봉(1시간·4시간)이 꺾여 마감(음봉이고 앞 종가보다 낮음, 고점 뒤 3봉 안) → 다음 시가 SHORT. 앞 단계가 끝난 뒤, 앞 진입 이후 새 최고가가 나야 다음 단계.
 마지막 = 1단계 이상을 거친 뒤, 고점에서 40% 이상 무너지고 그 저점에서 30% 이상 튄 다음 TF 봉 종가가 반등 고점보다 12% 이상 내려오면 SHORT(반등 고점 < 고점). 고점마다 한 번 — 마지막이 손실이고 새 최고가가 나면 다음 단계로 이어 감.
 나가기: 손절 S 15·25·35% · 단계 익절 P 20·40% · 마지막 익절 F 40·60% · 모두 최대 7일. 비용 0.2% + 실제 펀딩. 순환은 마지막이 이익이거나 고점 뒤 30일이면 끝.
 금액: 같은 금액(100씩) / 키움(100·300·1,200·2,400, 마지막이 2,400). 24칸 × 금액 2.
 고르기 2021~2023 순환 40번 이상 중 순환 평균(든 돈 단위 USDT)의 주 묶음 90% 하한 최대(금액 방식마다 하나). 확인 2024~2026-11: 평균·하한 > 0, 5종목 빼도 > 0, 좋은 5주 빼도 > 0.
 새 자료 = 2026-12(지금 상장·크게 움직인 44종목). 주문 없음."""
import os, json, sys, time
import numpy as np
from concurrent.futures import ProcessPoolExecutor
P = os.environ["PANEL"]; J = json.load(open(P + ".json")); T0 = J["t0"]; DEC = os.environ.get("MODE") == "dec"
if DEC: _F = json.load(open(os.environ["OUTDIR"] + "/dec1h_fund.json")); fund = lambda s: (np.array([x[0] for x in _F[s]]), np.array([x[1] for x in _F[s]]))
else: from big_win_short_funding_lib import fund
CFG = [(tf, S, p, F) for tf in (1, 4) for S in (.15, .25, .35) for p in (.2, .4) for F in (.4, .6)]; MULT = (3, 10, 20); SIZE = {"같은 금액": (100, 100, 100, 100), "키움": (100, 300, 1200, 2400)}


def sym(j, want=None):
    x = np.asarray(np.load(P, mmap_mode="r")[:, j], "f8"); f = np.where(np.isfinite(x[:, 3]))[0]
    if len(f) < 800: return []
    a0 = f[0] // 4 * 4; x = x[a0:f[-1] + 1]; o, h, l, c, q = x.T; n = len(c); bad = ~np.isfinite(c); c = c[np.maximum.accumulate(np.where(bad, 0, np.arange(n)))]; o, h, l = (np.where(bad, c, z) for z in (o, h, l)); q = np.nan_to_num(q); qs = np.concatenate([[0], np.cumsum(q)])
    from numpy.lib.stride_tricks import sliding_window_view as sw
    h7 = np.full(n, np.inf); h7[167:] = sw(h, 168).max(1); l30 = np.full(n, np.nan); w = min(720, n); l30[w - 1:] = sw(l, w).min(1)
    for i in range(min(w, n)): l30[i] = l[:i + 1].min()
    hot = np.where((h7 >= 3 * l30) & np.isfinite(h7))[0]
    if not len(hot): return []
    kf, rf = fund(J["syms"][j]); out = []; warm = 336
    def turn(t, tf):
        if tf == 1: return c[t] < o[t] and c[t] < c[t - 1]
        return t % 4 == 3 and c[t] < o[t - 3] and c[t] < c[t - 4]
    for ci, (tf, S, p, F) in enumerate(CFG):
        if want is not None and ci != want: continue
        t = max(warm, hot[0]); st = 0; pk = 0.; pt = 0; legs = []; free = t; hi = iter(hot); fp = 0.
        while t < n - 1:
            if st == 0:                                                       # 순환 밖: 폭등 구간으로 건너뜀
                k = np.searchsorted(hot, t)
                if k >= len(hot): break
                t = max(t, hot[k])
                if t >= n - 1: break
            if bad[t]: t += 1; continue
            go = None
            a = max(0, t - 167); top = h7[t]
            if st < 3 and h[max(0, t - 3 * tf + 1):t + 1].max() >= top and top > pk and turn(t, tf) and qs[t + 1] - qs[max(0, t - 23)] >= 1e7:
                b = max(0, t - 3 * tf + 1) + int(np.argmax(h[max(0, t - 3 * tf + 1):t + 1]))
                if top / l30[b] >= MULT[st]: go = st
            if go is None and st > 0:
                s0 = legs[0][1]; m = s0 + int(np.argmax(h[s0 - 3 * tf:t + 1])) - 3 * tf; H = h[m]
                if t > m + 2 and H > fp:
                    lo = m + 1 + int(np.argmin(l[m + 1:t + 1]))
                    # 무너짐 뒤 첫 반등: 반등 고점은 저점 뒤 최고
                    if l[lo] <= .6 * H and lo < t:
                        r = h[lo + 1:t + 1].max()
                        if r >= 1.3 * l[lo] and r < H and c[t] <= .88 * r and (tf == 1 or t % 4 == 3) and qs[t + 1] - qs[max(0, t - 23)] >= 1e7: go = 3
                if go is None and t - m > 720: st = 0; pk = fp = 0.; out.append((ci, J["syms"][j], legs)) ; legs = []; t += 1; continue
            if go is None: t += 1; continue
            e = o[t + 1]; tp = F if go == 3 else p; r = None; end = min(n - 1, t + 168); i = t + 1
            for i in range(t + 1, end + 1):
                op = e if i == t + 1 else o[i]
                if h[i] >= e * (1 + S): r = -(max(e * (1 + S), op) / e - 1); break
                if i > t + 1 and l[i] <= e * (1 - tp): r = tp; break
            if r is None: r = 1 - c[i] / e
            fd = 0.
            if len(kf): u, v = np.searchsorted(kf, [T0 + a0 + t + 2, T0 + a0 + i + 1]); fd = rf[u:v].sum()
            pk = max(top, pk) if go < 3 else pk; legs.append((go, t + 1, i, e, r - .002 + fd)); st = go + 1 if go < 3 else st
            if go == 3: fp = H
            if go == 3 and r > 0: out.append((ci, J["syms"][j], legs)); legs = []; st = 0; pk = fp = 0.; t = i + 24
            else: t = max(i, t + 1)
        if legs: out.append((ci, J["syms"][j], legs))
    return [(ci, s, [(g, (T0 + a0 + b) * 3600, (T0 + a0 + e) * 3600, px, r) for g, b, e, px, r in L]) for ci, s, L in out]


def main():
    if "magma" in sys.argv:
        for ci in (5, 7, 17, 19):
            print("칸", CFG[ci]); tot = [0, 0]
            for _, s, L in sym(J["syms"].index("MAGMAUSDT"), ci):
                for g, b, e, px, r in L:
                    print("  ", ("일반", "극단", "초극단", "마지막")[g], time.strftime("%m-%d %H", time.localtime(b)), f"{px:.4f} → {time.strftime('%m-%d %H', time.localtime(e))} {r*100:+.1f}%"); tot[0] += 100 * r; tot[1] += SIZE["키움"][g] * r
            print(f"   합 같은 금액 {tot[0]:+.0f} · 키움 {tot[1]:+.0f}")
        return
    with ProcessPoolExecutor(6) as ex: R = [y for x in ex.map(sym, range(len(J["syms"])), chunksize=8) for y in x]
    rng = np.random.default_rng(3); lo_, hi_ = (1796083200, 9e9) if DEC else (1609459200, 1796083200 - 14 * 86400); S1 = 1704067200
    def st(V, sz):
        r = np.array([sum(sz[g] * x for g, _, _, _, x in L) for _, _, L in V]); 
        if len(r) < 5: return None
        u, z = np.unique([L[0][1] // 604800 for _, _, L in V], return_inverse=True); A, B = np.bincount(z, r), np.bincount(z); ix = rng.integers(0, len(u), (3000, len(u))); lo = np.quantile(A[ix].sum(1) / B[ix].sum(1), .1); w5 = r[~np.isin(z, np.argsort(A)[-5:])]; u, z = np.unique([s for _, s, _ in V], return_inverse=True); s5 = r[~np.isin(z, np.argsort(np.bincount(z, r))[-5:])]
        return len(r), r.mean(), lo, w5.mean() if len(w5) else -9, s5.mean() if len(s5) else -9, (r > 0).mean(), r.min(), r.sum()
    sh = lambda q: "없음" if q is None else f"{q[0]:4d}번 평균 {q[1]:+7.1f} 하한 {q[2]:+7.1f} 5주빼면 {q[3]:+7.1f} 5종목빼면 {q[4]:+7.1f} 이김 {q[5]*100:.0f}% 최악 {q[6]:.0f} 합 {q[7]:+.0f}"
    for nm, sz in SIZE.items():
        T = []
        for ci, cf in enumerate(CFG):
            V = [r for r in R if r[0] == ci and lo_ <= r[2][0][1] < hi_]; a, b = (st([r for r in V if r[2][0][1] < S1], sz), st([r for r in V if r[2][0][1] >= S1], sz)); T.append((a, b)); print(nm, cf, "|", sh(a), "|", sh(b))
        if DEC: continue
        C = [(a[2], ci) for ci, (a, b) in enumerate(T) if a and a[0] >= 40 and a[1] > 0]
        if C: ci = max(C)[1]; b = T[ci][1]; print("★ 고름", nm, CFG[ci], "확인", sh(b), "→", "통과" if min(b[1:5]) > 0 else "탈락")
        else: print("★", nm, "고를 칸 없음")
    print("단계별 한 건 평균 %"); 
    for ci, cf in enumerate(CFG):
        s = []
        for g in range(4):
            for y in ((0, S1), (S1, 9e9)): v = [x for r in R if r[0] == ci for gg, b, _, _, x in r[2] if gg == g and lo_ <= b < hi_ and y[0] <= b < y[1]]; s.append(f"{np.mean(v)*100:+.1f}({len(v)})" if v else "-")
        print("  ", cf, " ".join(f"{n} {s[2*i]}/{s[2*i+1]}" for i, n in enumerate(("일반", "극단", "초극단", "마지막"))))


if __name__ == "__main__": main()
