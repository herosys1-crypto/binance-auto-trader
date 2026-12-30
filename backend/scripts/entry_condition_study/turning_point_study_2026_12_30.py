"""하락 뒤 상승 초입(LONG)·상승 뒤 하락 초입(SHORT) (2026-12-30 사장님 「하락후 상승 초입을 찾아주고 상승후 하락을 찾아줘」)

사전등록(결과 보기 전 고정 · Claude가 정함)
 자료·종목: chart_winrate_study_2026_12_30 과 같음(684종목 · 4시간봉·일봉 · 하루 거래대금 중앙값 ≥ 5백만 USDT). 펀딩은 실제 자료를 거래마다 더함.
 상태: 하락 뒤 = 최근 30일 고점에서 30%(깊게 50%) 넘게 내려온 저점이 최근 10일 안에 있음. 상승 뒤 = 최근 30일 저점에서 50%(크게 100%) 넘게 오른 고점이 최근 10일 안에 있음.
 전환 신호 8개(SHORT 은 거울): T1 20선 위로 마감 · T2 20봉 고점 돌파 마감 · T3 저점 높인 뒤 직전 반등 고점 돌파 · T4 20선이 50선을 위로 · T5 MACD 상향 · T6 RSI 50 위로 · T7 20선 위 마감 + 거래량 2배 · T8 200선 위로 마감.
   시장 조건: 없음 / BTC 도 20선 같은 쪽. 같은 종목 10봉 안 되풀이는 버림. → 봉 2 × 깊이 2 × 신호 8 × 시장 2 = 방향마다 64칸.
 진입 = 다음 봉 시가. 손절 = 그 저점(고점) 바로 너머. 손절 거리 3~25% 인 것만. 익절 = 손절 거리의 2배. 최장 30일. 같은 봉에 둘 다 닿으면 손절. 비용 0.14%.
   「초입이 맞았다」 = 저점을 다시 깨기 전에 익절에 닿음. 본전 승률은 약 33%.
 고르기 = 2021~2023 100건 이상, 건당 R(손절 거리를 1로 본 손익) 상위 3칸(방향마다). 확인 = 2024-01~2026-11.
 쓸 만함 = 확인에서 ① 펀딩 뒤 건당 R > 0 이고 월 묶음 90% 하한 > 0 ② 같은 날 같은 상태인데 신호 없는 종목보다 R 이 나음(하한 > 0) ③ 해마다 이익 ④ 가장 좋은 3개월 빼도 이익 ⑤ 100건 이상.
연구 전용 · 주문 없음. 실행: … <4|24> <1|-1> → 칸 저장, … pick <1|-1>"""
import pickle
import big_win_pattern_study_2026_12_30 as W
from big_win_pattern_study_2026_12_30 import *
from big_win_short_funding_lib import fund
OUT = os.environ["PANEL"] + ".tp_"


def signals(I, tf, s, ref):
    """s=-1 은 가격 부호를 뒤집어 같은 식을 쓴다."""
    c, h, l = (I["c"], I["h"], I["l"]) if s > 0 else (-I["c"], -I["l"], -I["h"]); e20, e50, e200 = (s * I[k] for k in ("e20", "e50", "e200")); x = lambda a, b: (a > b) & (sft(a) <= sft(b))      # noqa: E731
    hi20 = I["H20"] if s > 0 else -I["L20"]; vol = I["v"] > 2 * I["v20"]; r = s * (I["rsi"] - 50); hs = s * I["hist"]; l5 = roll(l, 5, np.min); hl = l5 > ref; swing = sft(roll(h, 10, np.max))
    return {"T1 20선 넘어 마감": x(c, e20), "T2 20봉 돌파": (c > hi20) & (sft(c) <= sft(hi20)), "T3 저점 높인 뒤 돌파": hl & (c > swing) & (sft(c) <= sft(swing)), "T4 20·50선 교차": x(e20, e50), "T5 MACD 전환": (hs > 0) & (sft(hs) <= 0), "T6 RSI 50 넘음": (r > 0) & (sft(r) <= 0), "T7 20선+거래량 2배": x(c, e20) & vol, "T8 200선 넘어 마감": x(c, e200)}


def state(I, tf, s, deep):
    d = 24 // tf; h, l = I["h"], I["l"]; a, z = roll(h, 30 * d, np.max), roll(l, 30 * d, np.min)
    if s > 0: ref = roll(l, 10 * d, np.min); return (ref <= z * 1.0001) & (ref < (1 - (.5 if deep else .3)) * a), ref
    ref = roll(h, 10 * d, np.max); return (ref >= a * .9999) & (ref > (2. if deep else 1.5) * z), -ref


def sim(I, i, j, s, ref, mx):
    o, h, l, c = (I[k] for k in "ohlc"); n = len(o); e = o[i + 1, j].astype("f8"); st = np.abs(ref[i, j]).astype("f8") * (1 - s * .002); rk = s * (e - st) / e; ok = np.isfinite(e) & (rk >= .03) & (rk <= .25); i, j, e, st, rk = i[ok], j[ok], e[ok], st[ok], rk[ok]; tp = e * (1 + s * 2 * rk); r = np.full(len(i), np.nan); x = np.zeros(len(i), int); al = np.arange(len(i)); last = e.copy()
    for k in range(1, mx + 1):
        ii = i[al] + k; f = ii < n; al, ii = al[f], ii[f]; jj = j[al]; O_, H, L, C = o[ii, jj], h[ii, jj], l[ii, jj], c[ii, jj]; g = ~np.isfinite(C); r[al[g]] = s * (last[al[g]] / e[al[g]] - 1); a = ~g & ((L <= st[al]) if s > 0 else (H >= st[al])); px = np.where((O_ < st[al]) if s > 0 else (O_ > st[al]), O_, st[al]); r[al[a]] = s * (px[a] / e[al[a]] - 1); b = ~g & ~a & ((H >= tp[al]) if s > 0 else (L <= tp[al])); r[al[b]] = 2 * rk[al[b]]; x[al] = ii; q = ~g & ~a & ~b; al = al[q]; last[al] = C[q]
        if not len(al): break
    r[al] = s * (last[al] / e[al] - 1); return i, j, rk, r - COST, x


def cells(tf, s):
    b, t = bars(tf); I = ind(b, tf); E = (I["q"] >= 5e6) & np.isfinite(I["e200"]); mx = 30 * 24 // tf; jb = J["syms"].index("BTCUSDT"); mk = (s * (I["c"][:, jb] - I["e20"][:, jb]) > 0)[:, None]; T = (t >= S0) & (t < M1 - 31 * 86400); out = []; bs = []
    for deep in (0, 1):
        sta, ref = state(I, tf, s, deep); X = signals(I, tf, s, ref); base = E & sta & T[:, None]; anyx = np.zeros(E.shape, bool)
        for g in X.values(): anyx |= g
        i, j = np.where(base & ~anyx); q = np.arange(len(i)) % (6 if tf == 4 else 1) == 0; i, j, rk, r, x = sim(I, i[q], j[q], s, ref, mx); bs.append((t[i], r / rk))
        for nm, g in X.items():
            for m in (0, 1):
                k = dedup(base & g & (mk if m else True)); i, j, rk, r, x = sim(I, *np.where(k), s, ref, mx); fd = np.zeros(len(i))
                for u in range(len(i)):
                    kf, rf = fund(J["syms"][j[u]])
                    if len(kf): a, z = np.searchsorted(kf, [t[i[u] + 1] // 3600 + 1, t[x[u]] // 3600 + 1]); fd[u] = -s * rf[a:z].sum()
                out.append((f"{'일봉' if tf == 24 else '4시간봉'} {'깊게' if deep else '보통'} {nm}{' +BTC' if m else ''}", deep, t[i], j, rk, r, fd, x - i))
    pickle.dump((out, bs), open(f"{OUT}{tf}_{s}.pkl", "wb")); print(tf, s, "끝", len(out))


def boot2(m, v):
    u, z = np.unique(m, return_inverse=True); a, n = np.bincount(z, v), np.bincount(z); g = np.random.default_rng(1).integers(0, len(u), (3000, len(u))); return np.quantile(a[g].sum(1) / n[g].sum(1), .05), a, z


def pick(s):
    R = []
    for tf in (4, 24):
        out, bs = pickle.load(open(f"{OUT}{tf}_{s}.pkl", "rb"))
        for nm, deep, t, j, rk, r, fd, hold in out:
            tb, rb = bs[deep]; u, z = np.unique(tb // 86400, return_inverse=True); mu = np.bincount(z, rb) / np.bincount(z); p = np.clip(np.searchsorted(u, t // 86400), 0, len(u) - 1); bm = np.where(u[p] == t // 86400, mu[p], np.nan); v = (r + fd) / rk; a = t < S1
            if a.sum() >= 100: R.append((v[a].mean(), nm, t, v, bm, r / rk, fd / rk, a, rk, hold))
    R.sort(key=lambda x: -x[0]); cf = [x[3][~x[7]].mean() for x in R]; print(f"{'LONG 하락 뒤 상승 초입' if s > 0 else 'SHORT 상승 뒤 하락 초입'} 칸 {len(R)} · 확인에서 이익 칸 {sum(c > 0 for c in cf)} · 고르기↔확인 상관 {np.corrcoef([x[0] for x in R], cf)[0,1]:.2f}")
    for k, (g, nm, t, v, bm, r0, fd, a, rk, hold) in enumerate(R[:8]):
        c = ~a; w, tt = v[c], t[c]; m = tt // (30.44 * 86400); lo, tot, z = boot2(m, w); d = (r0 - bm)[c]; fin = np.isfinite(d); l2 = boot2(m[fin], d[fin])[0]; keep = ~np.isin(z, np.argsort(-tot)[:3]); yy = [w[(tt >= D(f"{y}-01-01")) & (tt < D(f"{y+1}-01-01"))].mean() for y in (2024, 2025, 2026)]
        ok = [w.mean() > 0 and lo > 0, l2 > 0, all(y > 0 for y in yy), w[keep].mean() > 0, len(w) >= 100]; print(f" {'★' if k < 3 else ' '}{nm}: 고르기 {a.sum()}건 {g:+.2f}R → 확인 {len(w)}건 맞은 비율 {(r0[c] > 1.5).mean()*100:.0f}% 승률 {(w>0).mean()*100:.0f}% 건당 {w.mean():+.2f}R(하한 {lo:+.2f} · 펀딩 {fd[c].mean():+.2f}) 손절폭 {np.median(rk[c])*100:.0f}% 신호 없는 종목보다 {d[fin].mean():+.2f}(하한 {l2:+.2f}) 해마다 {'/'.join(f'{y:+.2f}' for y in yy)} 3개월 빼면 {w[keep].mean():+.2f} {[int(q) for q in ok]} {'통과' if all(ok) else ''}")


if __name__ == "__main__": pick(int(sys.argv[2])) if sys.argv[1] == "pick" else cells(int(sys.argv[1]), int(sys.argv[2]))
