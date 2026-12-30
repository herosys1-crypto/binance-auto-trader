"""한 번 이길 때 크게 버는 차트 자리 — LONG·SHORT (2026-12-30 사장님 「롱에서 큰수익을 내는 패턴을 찾아주고 숏도 찾아줘」)

사전등록(결과 보기 전 고정 · Claude가 정함)
 자료·종목·봉: chart_winrate_study_2026_12_30 과 같음(684종목, 4시간봉·일봉, 하루 거래대금 중앙값 ≥ 5백만 USDT).
 진입 = 신호 봉 다음 시가. 청산 = 손실은 짧게·이익은 길게: 첫 손절 2 ATR(진입 때), 그 뒤 가장 좋은 종가에서 4 ATR 되돌리면 나감, 최장 4시간봉 180봉(30일)·일봉 60일. 갭이면 시가로 나감. 비용 왕복 0.14%.
 패턴 = 앞 시험 26개 + 큰 움직임용 6개, 각각 LONG·SHORT 두 방향 × 추세(전체·EMA200 위·아래). 같은 종목은 10봉 안의 되풀이 신호를 버린다.
 고르기 = 2021~2023: 100건 이상, 비용 뒤 이익이면서 같은 시각 아무 종목 같은 방향보다 건당 손익이 가장 많이 나은 3칸(봉 2 × 방향 2 = 모두 12칸). 확인 = 2024-01~2026-11.
 쓸 만함 = 확인에서 ① 건당 이익 > 0 이고 번 돈 ÷ 잃은 돈 ≥ 1.3 ② 무작위보다 나은 몫의 월 묶음 재추출 90% 하한 > 0 ③ 2024·25·26 모두 이익 ④ 가장 좋은 3개월을 빼도 이익 ⑤ 큰 이익(+30% 이상) 비율이 무작위의 1.3배 이상 ⑥ 100건 이상.
연구 전용 · 주문 없음 · 펀딩 미포함(통과한 것만 따로 더한다). 실행: … <4|24> <1|-1>"""
import chart_winrate_study_2026_12_30 as K
from chart_winrate_study_2026_12_30 import *
S0, S1, M1 = D("2021-01-01"), D("2024-01-01"), END


def trail(I, E, side, mx):
    """대상 봉만 펴서 계산 → 전체 모양 배열."""
    o, h, l, c, atr = (I[k] for k in ("o", "h", "l", "c", "atr")); n, m = o.shape; i, j = np.where(E[:-1] & np.isfinite(o[1:]) & (atr[:-1] > 0)); e = o[i + 1, j].astype("f8"); A = atr[i, j].astype("f8"); st = e - side * 2 * A; best = e.copy(); r = np.full(len(i), np.nan); al = np.arange(len(i)); last = e.copy()
    for k in range(1, mx + 1):
        ii = i[al] + k; f = ii < n; r[al[~f]] = np.nan; al = al[f]; ii = ii[f]; jj = j[al]; op, H, L, C = o[ii, jj], h[ii, jj], l[ii, jj], c[ii, jj]; g = ~np.isfinite(C); r[al[g]] = side * (last[al[g]] / e[al[g]] - 1); s = st[al]; hit = ~g & ((L <= s) if side > 0 else (H >= s)); px = np.where((op < s) if side > 0 else (op > s), op, s); r[al[hit]] = side * (px[hit] / e[al[hit]] - 1)
        q = ~g & ~hit; al = al[q]; C = C[q]; last[al] = C; best[al] = np.maximum(best[al], C) if side > 0 else np.minimum(best[al], C); t = best[al] - side * 4 * A[al]; st[al] = np.maximum(st[al], t) if side > 0 else np.minimum(st[al], t)
        if not len(al): break
    r[al] = side * (last[al] / e[al] - 1); R = np.full(o.shape, np.nan, "f4"); R[i, j] = r - COST; return R


def more(I, tf):
    c, h, l, v = (I[k] for k in "chlv"); d = 24 // tf; H90, L90 = sft(roll(h, 90 * d, np.max)), None; w = roll(h, 60, np.max) / roll(l, 60, np.min) - 1; wq = sft(w) < np.nanmedian(w, 1, keepdims=True) * .6; top = np.fmax.accumulate(np.where(np.isfinite(h), h, -np.inf), 0); d1 = c / sft(c, d) - 1; pump = np.nan_to_num(roll(np.nan_to_num(d1), 3 * d, np.max)) > .5
    return {"90일 신고가+거래량 5배": (c > H90) & (v > 5 * I["v20"]), "긴 횡보 뒤 55봉 돌파": wq & (c > I["H55"]), "긴 횡보 뒤 55봉 이탈": wq & (c < I["L55"]), "고점 −80% 뒤 EMA200 회복": (c < .2 * top) & (c > I["e200"]) & (sft(c) <= sft(I["e200"])), "EMA200 아래로 이탈": (c < I["e200"]) & (sft(c) >= sft(I["e200"])), "하루 +50% 뒤 고점 −15%": pump & (c < .85 * roll(h, 3 * d, np.max)) & (sft(c) >= .85 * sft(roll(h, 3 * d, np.max)))}


def dedup(g):
    o = np.zeros(g.shape, bool); nx = np.zeros(g.shape[1], int)
    for i in np.where(g.any(1))[0]: k = g[i] & (nx <= i); o[i] = k; nx[k] = i + 10
    return o


def main(tf, s):
    t0 = time.time(); b, t = bars(tf); I = ind(b, tf); E = (I["q"] >= 5e6) & np.isfinite(I["e200"]); mx = 180 if tf == 4 else 60; R = trail(I, E, s, mx); R[-mx:] = np.where(np.isfinite(R[-mx:]), np.nan, R[-mx:]); f = np.isfinite(R); n = np.maximum(f.sum(1), 1); mu = np.nansum(R, 1) / n; bg = ((R >= .3) & f).sum(1) / n; side = "LONG" if s > 0 else "SHORT"
    P = {k: v[1] for k, v in pats(I, tf).items()}; P.update(more(I, tf)); up = I["c"] > I["e200"]; mon = (np.datetime64("1970-01-01") + (t // 86400).astype(int)).astype("M8[M]").astype(int); res = []
    def g(sig, a, z): i, j = np.where(sig & f & ((t >= a) & (t < z))[:, None]); return i, R[i, j]                      # noqa: E306
    for nm, a, z in (("고르기", S0, S1), ("확인", S1, M1)): x = g(E, a, z)[1]; print(f"[{tf}h {side}] 아무 데나 {nm}: 승률 {(x>0).mean()*100:.0f}% 건당 {x.mean()*100:+.2f}% 큰 이익 {(x>=.3).mean()*100:.1f}%")
    for nm, p in P.items():
        for cn, cx in (("전체", True), ("EMA200 위", up), ("EMA200 아래", ~up)):
            q = dedup(E & p & cx); i, x = g(q, S0, S1); y = g(q, S1, M1)
            if len(x) >= 100 and x.mean() > 0: res.append(((x - mu[i]).mean(), f"{nm} · {cn}", q, x, (y[1] - mu[y[0]]).mean() if len(y[1]) else np.nan, y[1]))
    res.sort(key=lambda r: -r[0]); print(f" 이익이던 칸 {len(res)} / {len(P)*3} · 고르기↔확인 상관 {np.corrcoef([[r[0], r[4]] for r in res if len(r[5]) >= 50], rowvar=False)[0,1]:.2f} · {time.time()-t0:.0f}초")
    for k, (d0, nm, q, x, _, _) in enumerate(res[:8]):
        i, y = g(q, S1, M1)
        if len(y) < 100: print(f"  {nm}: 확인 {len(y)}건 — 부족"); continue
        m = mon[i]; u, z = np.unique(m, return_inverse=True); dz = np.bincount(z, y - mu[i]); cz = np.bincount(z); rg = np.random.default_rng(1).integers(0, len(u), (3000, len(u))); lo = np.quantile(dz[rg].sum(1) / cz[rg].sum(1), .05); tot = np.bincount(z, y); keep = ~np.isin(z, np.argsort(-tot)[:3]); pf = y[y > 0].sum() / -y[y < 0].sum(); big = (y >= .3).mean(); yy = [y[(t[i] >= D(f"{v}-01-01")) & (t[i] < D(f"{v+1}-01-01"))] for v in (2024, 2025, 2026)]
        ok = [y.mean() > 0 and pf >= 1.3, lo > 0, all(len(w) and w.mean() > 0 for w in yy), y[keep].mean() > 0, big >= 1.3 * bg[i].mean()]
        print(f"  {'★' if k < 3 else ' '}{nm}: 고르기 {len(x)}건 {x.mean()*100:+.1f}%(무작위차 {d0*100:+.1f}) → 확인 {len(y):,}건 승률 {(y>0).mean()*100:.0f}% 건당 {y.mean()*100:+.2f}% 이길 때 {y[y>0].mean()*100:+.0f}% 질 때 {y[y<0].mean()*100:.0f}% 손익비 {pf:.2f} · 무작위차 {(y-mu[i]).mean()*100:+.2f}(하한 {lo*100:+.2f}) · +30% {big*100:.0f}% vs {bg[i].mean()*100:.0f}% · 해마다 {'/'.join(f'{w.mean()*100:+.1f}' if len(w) else '-' for w in yy)} · 3개월 빼면 {y[keep].mean()*100:+.2f}% {[int(v) for v in ok]} {'통과' if all(ok) else ''}")


if __name__ == "__main__": main(int(sys.argv[1]), int(sys.argv[2]))
