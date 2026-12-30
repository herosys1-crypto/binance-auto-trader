"""차트를 보고 들어가면 이길 확률이 높은 자리가 있나 (2026-12-30 사장님 「차트를 보고 진입해서 성공확율이 높은 방법을 찾아줘」)

사전등록(결과 보기 전 고정 · Claude가 정함)
 자료: 바이낸스 선물 1시간봉 684종목(상장폐지 포함) 2020-01~2026-11 → 4시간봉·일봉. 최근 30일 하루 거래대금 중앙값 ≥ 5백만 USDT, 상장 30일 지난 것만.
 진입 = 패턴이 나온 봉이 끝난 뒤 다음 봉 시가. 익절·손절 = 같은 거리(1.5 × ATR14) → 승률이 청산 폭이 아니라 진입 실력을 보여 준다(아무 데나 들어가면 약 50%).
   같은 봉에서 둘 다 닿으면 손절로 센다. 30봉 안에 안 닿으면 그때 종가로 닫는다. 비용 왕복 0.14%. 승 = 비용 뒤 이익.
 (가) 차트 패턴 26개(방향 고정) × 큰 추세(전체·EMA200 과 같은 쪽·반대쪽) × 4시간봉·일봉 = 156칸.
 (나) 기계 학습: 차트 특징 24개를 한꺼번에 보고 이길 확률을 매겨 가장 높은 1%·5% 만 진입(4시간봉, LONG·SHORT 따로).
 고르기 = 2021~2023(300건 이상, 같은 시각 아무 종목이나 같은 방향으로 샀을 때보다 승률이 가장 많이 높은 5칸). 확인 = 2024-01~2026-11.
 쓸 만함 = 확인 구간에서 ① 승률 ≥ 55% ② 비용 뒤 건당 이익 > 0 ③ 같은 시각 무작위보다 승률 +3%p 이상, 주 단위 묶음 재추출 90% 하한 > 0 ④ 2024·2025·2026 모두 무작위보다 높음 ⑤ 100건 이상.
 참고 표: 같은 진입에 익절:손절 거리를 1:1 / 1:2 / 1:4 로 바꿀 때 승률과 건당 손익(승률만 높이는 착시 확인).
연구 전용 · 주문 없음. PANEL=pall.npy 필요. 실행: … pat | ml"""
import json, os, sys, time, warnings; warnings.filterwarnings("ignore")
import numpy as np
P = os.environ["PANEL"]; J = json.load(open(P + ".json")); T0 = J["t0"] * 3600; COST = .0014; KA = 1.5; HOLD = 30
D = lambda s: int((np.datetime64(s) - np.datetime64("1970-01-01")).astype(int)) * 86400      # noqa: E731
END = D("2026-12-01")


def bars(tf):
    a = np.load(P, mmap_mode="r"); n = (END - T0) // 3600 // tf * tf; o = np.empty((n // tf, a.shape[1], 5), "f4")
    for s in range(0, a.shape[1], 60):
        x = np.array(a[:n, s:s + 60]).reshape(n // tf, tf, -1, 5); ok = np.isfinite(x[..., 3]).all(1)
        y = np.stack([x[:, 0, :, 0], x[..., 1].max(1), x[..., 2].min(1), x[:, -1, :, 3], x[..., 4].sum(1)], -1); y[~ok] = np.nan; o[:, s:s + 60] = y
    return o, T0 + np.arange(n // tf) * tf * 3600


def ema(x, n):
    r = np.full(x.shape, np.nan, "f4"); k = 2 / (n + 1); e = np.full(x.shape[1], np.nan, "f8"); c = np.zeros(x.shape[1])
    for i in range(len(x)):
        f = np.isfinite(x[i]); e = np.where(f, np.where(np.isfinite(e), e + k * (x[i] - e), x[i]), np.nan); c = np.where(f, c + 1, 0); r[i] = np.where(c >= n, e, np.nan)
    return r


def roll(x, n, fn):                                                        # 지금 봉 포함 n 봉
    r = np.full(x.shape, np.nan, "f4"); w = np.lib.stride_tricks.sliding_window_view(x, n, axis=0)
    for s in range(0, len(w), 1500): r[n - 1 + s:n - 1 + s + len(w[s:s + 1500])] = fn(w[s:s + 1500], -1)
    return r


def sft(x, k=1): r = np.full(x.shape, np.nan, "f4"); r[k:] = x[:-k]; return r


def ind(b, tf):
    o, h, l, c, v = (b[..., k] for k in range(5)); d = 24 // tf; pc = sft(c); tr = np.maximum(h - l, np.maximum(abs(h - pc), abs(l - pc))); dc = c - pc
    I = dict(o=o, h=h, l=l, c=c, v=v, atr=roll(tr, 14, np.mean), e20=ema(c, 20), e50=ema(c, 50), e200=ema(c, 200), m20=roll(c, 20, np.mean), s20=roll(c, 20, np.std), v20=sft(roll(v, 20, np.mean)))
    up, dn = ema(np.where(np.isfinite(dc), np.maximum(dc, 0), np.nan), 27), ema(np.where(np.isfinite(dc), np.maximum(-dc, 0), np.nan), 27); I["rsi"] = 100 * up / (up + dn)
    mc = ema(c, 12) - ema(c, 26); I["hist"] = mc - ema(mc, 9); I["mc"] = mc
    for n in (20, 55): I[f"H{n}"] = sft(roll(h, n, np.max)); I[f"L{n}"] = sft(roll(l, n, np.min))
    I["q"] = roll(v if J.get("quote", QUOTE) else v * c, 30 * d, np.median) * d; I["bw"] = I["s20"] / I["m20"]; I["bwmin"] = sft(roll(I["bw"], 100, np.min)); return I


QUOTE = True


def pats(I, tf):
    o, h, l, c, v, atr = (I[k] for k in ("o", "h", "l", "c", "v", "atr")); p = {k: sft(I[k]) for k in ("o", "h", "l", "c", "rsi", "hist")}; g, r = c > o, c < o; rng = h - l; body = abs(c - o); lo = np.minimum(o, c) - l; hi = h - np.maximum(o, c)
    ub, lb = I["m20"] + 2 * I["s20"], I["m20"] - 2 * I["s20"]; n24 = 24 // tf; ch10 = c / sft(c, 10) - 1; ch24 = c / sft(c, n24) - 1; vol2 = v > 2 * I["v20"]; m10 = sft(roll(l, 30, np.min), 10); x10 = sft(roll(h, 30, np.max), 10); lk, hk = roll(l, 3, np.min), roll(h, 3, np.max)
    sq = sft(I["bw"]) <= I["bwmin"] * 1.1; g3 = g & (sft(g.astype("f4")) == 1) & (sft(g.astype("f4"), 2) == 1); r3 = r & (sft(r.astype("f4")) == 1) & (sft(r.astype("f4"), 2) == 1); upT, dnT = (I["e20"] > I["e50"]), (I["e20"] < I["e50"]); pr = p["c"] < p["o"]; pg = p["c"] > p["o"]
    return {"장악형 양봉(하락 뒤)": (1, g & pr & (c > p["o"]) & (o <= p["c"]) & (sft(ch10) < -.05)), "장악형 음봉(상승 뒤)": (-1, r & pg & (c < p["o"]) & (o >= p["c"]) & (sft(ch10) > .05)),
        "망치(20봉 저점)": (1, (lo > 2 * body) & (hi < .3 * rng) & (l < I["L20"])), "유성(20봉 고점)": (-1, (hi > 2 * body) & (lo < .3 * rng) & (h > I["H20"])),
        "55봉 고점 돌파": (1, (c > I["H55"]) & (p["c"] <= I["H55"])), "55봉 저점 이탈": (-1, (c < I["L55"]) & (p["c"] >= I["L55"])),
        "돌파+거래량 2배": (1, (c > I["H55"]) & vol2), "이탈+거래량 2배": (-1, (c < I["L55"]) & vol2),
        "볼밴 하단 이탈 뒤 복귀": (1, (p["c"] < sft(lb)) & (c > lb)), "볼밴 상단 이탈 뒤 복귀": (-1, (p["c"] > sft(ub)) & (c < ub)),
        "RSI 25 아래서 반등": (1, (p["rsi"] < 25) & (I["rsi"] > p["rsi"]) & g), "RSI 75 위서 꺾임": (-1, (p["rsi"] > 75) & (I["rsi"] < p["rsi"]) & r),
        "상승 중 20선 눌림": (1, upT & (l <= I["e20"]) & (c > I["e20"]) & g), "하락 중 20선 반등": (-1, dnT & (h >= I["e20"]) & (c < I["e20"]) & r),
        "쌍바닥": (1, (abs(lk / m10 - 1) < .01) & g & (c > p["h"])), "쌍봉": (-1, (abs(hk / x10 - 1) < .01) & r & (c < p["l"])),
        "3연속 음봉+거래량": (1, r3 & vol2), "3연속 양봉+거래량": (-1, g3 & vol2), "수축 뒤 위로": (1, sq & (c > ub)), "수축 뒤 아래로": (-1, sq & (c < lb)),
        "MACD 상향(0 아래)": (1, (p["hist"] < 0) & (I["hist"] > 0) & (I["mc"] < 0)), "MACD 하향(0 위)": (-1, (p["hist"] > 0) & (I["hist"] < 0) & (I["mc"] > 0)),
        "가짜 돌파(고점 못 지킴)": (-1, (h > I["H55"]) & (c < I["H55"]) & r), "가짜 이탈(저점 회복)": (1, (l < I["L55"]) & (c > I["L55"]) & g),
        "하루 +20% 뒤 음봉": (-1, (sft(ch24) > .2) & r), "하루 −20% 뒤 양봉": (1, (sft(ch24) < -.2) & g)}


def outcome(I, side, kt=KA, ks=KA):
    """i 봉에서 신호 → i+1 시가 진입. 비용 뒤 수익률."""
    o, h, l, c, atr = (I[k] for k in ("o", "h", "l", "c", "atr")); n = len(o); e = np.full(o.shape, np.nan, "f4"); e[:-1] = o[1:]; tp, sl = e + side * kt * atr, e - side * ks * atr; R = np.full(o.shape, np.nan, "f4"); op = np.isfinite(e) & np.isfinite(atr) & (atr > 0); last = e.copy()
    for k in range(1, HOLD + 1):
        H, L, C = (np.full(o.shape, np.nan, "f4") for _ in range(3)); H[:n - k], L[:n - k], C[:n - k] = h[k:], l[k:], c[k:]
        s = op & ((L <= sl) if side > 0 else (H >= sl)); R[s] = (side * (sl / e - 1))[s]; op &= ~s; t = op & ((H >= tp) if side > 0 else (L <= tp)); R[t] = (side * (tp / e - 1))[t]; op &= ~t
        gone = op & ~np.isfinite(C); R[gone] = (side * (last / e - 1))[gone]; op &= ~gone; last = np.where(op, C, last)
    R[op] = (side * (last / e - 1))[op]; R[-HOLD:] = np.nan; return R - COST


def ev(sig, R, B, t, a, b):
    i, j = np.where(sig & np.isfinite(R) & ((t >= a) & (t < b))[:, None]); x = R[i, j]; return i, x, (x > 0) - B[0][i], x - B[1][i]


def boot(w, y, n=1000):
    u, k = np.unique(w, return_inverse=True); s, c = np.bincount(k, y), np.bincount(k); r = np.random.default_rng(1); q = r.integers(0, len(u), (n, len(u))); return float(np.quantile(s[q].sum(1) / c[q].sum(1), .05))


def judge(nm, sig, R, B, t):
    i, x, dw, dr = ev(sig, R, B, t, D("2024-01-01"), END)
    if len(x) < 100: print("  ", nm, "확인 건수 부족", len(x)); return
    ys = [dw[(t[i] >= D(f"{y}-01-01")) & (t[i] < D(f"{y + 1}-01-01"))] for y in (2024, 2025, 2026)]; lo = boot(t[i] // (7 * 86400), dw); w = (x > 0).mean(); ok = [w >= .55, x.mean() > 0, dw.mean() >= .03 and lo > 0, all(len(q) and q.mean() > 0 for q in ys)]
    print(f"   {nm}: 확인 {len(x):,}건 승률 {w*100:.1f}% · 건당 {x.mean()*100:+.2f}% · 무작위보다 승률 {dw.mean()*100:+.1f}%p(하한 {lo*100:+.1f}) 손익 {dr.mean()*100:+.2f}% · 해마다", "/".join(f"{q.mean()*100:+.1f}" if len(q) else "-" for q in ys), ok, "통과" if all(ok) else "탈락", flush=True)


def prep(tf):
    b, t = bars(tf); I = ind(b, tf); E = (I["q"] >= 5e6) & np.isfinite(I["e200"]); R, B = {}, {}
    for s in (1, -1): R[s] = outcome(I, s); x = np.where(E, R[s], np.nan); f = np.isfinite(x); n = np.maximum(f.sum(1), 1); B[s] = (((x > 0) & f).sum(1) / n, np.nan_to_num(x).sum(1) / n)
    return I, t, E, R, B


def pat():
    for tf in ([int(sys.argv[2])] if len(sys.argv) > 2 else (4, 24)):
        t0 = time.time(); I, t, E, R, B = prep(tf); PT = pats(I, tf); res = []; a, m = D("2021-01-01"), D("2024-01-01"); ctx = {"전체": E, "추세 쪽": None, "추세 반대": None}; up = I["c"] > I["e200"]
        for s in (1, -1):
            for nm, u, w in (("고르기", a, m), ("확인", m, END)): i, x, _, _ = ev(E, R[s], B[s], t, u, w); print(f"[{tf}h] 아무 데나 {'LONG' if s > 0 else 'SHORT'} {nm} 승률 {(x > 0).mean()*100:.1f}% 건당 {x.mean()*100:+.2f}%")
        for nm, (s, g) in PT.items():
            for cn in ctx:
                q = E & g & (True if cn == "전체" else (up == (s > 0)) if cn == "추세 쪽" else (up != (s > 0))); i, x, dw, dr = ev(q, R[s], B[s], t, a, m)
                j, y, ew, er = ev(q, R[s], B[s], t, m, END)
                if len(x) >= 300: res.append((dw.mean(), f"{nm} · {cn}", s, q, len(x), (x > 0).mean(), x.mean(), len(y), (y > 0).mean() if len(y) else np.nan, y.mean() if len(y) else np.nan, ew.mean() if len(y) else np.nan))
        res.sort(key=lambda r: -r[0]); print(f"[{tf}h] 칸 {len(res)} · {time.time()-t0:.0f}초\n | 패턴 | 고르기 건·승률·건당·무작위차 | 확인 건·승률·건당·무작위차 |")
        for r in res[:12]: print(f" | {r[1]} {'L' if r[2] > 0 else 'S'} | {r[4]:,} {r[5]*100:.1f}% {r[6]*100:+.2f}% {r[0]*100:+.1f} | {r[7]:,} {r[8]*100:.1f}% {r[9]*100:+.2f}% {r[10]*100:+.1f} |")
        z = np.array([[r[0], r[10]] for r in res]); print(" 고르기↔확인 상관", round(float(np.corrcoef(z.T)[0, 1]), 2), "· 확인 최고 승률 5칸(뒤늦게 본 것):", [(r[1], r[7], round(r[8] * 100, 1), round(r[9] * 100, 2)) for r in sorted(res, key=lambda r: -r[8] if r[7] >= 100 else 9)[:5]])
        for r in res[:5]: judge(r[1], r[3], R[r[2]], B[r[2]], t)
        r = res[0]
        for kt, ks in ((1.5, 1.5), (1, 2), (.75, 3)): x = outcome(I, r[2], kt, ks); i, y, _, _ = ev(r[3], x, B[r[2]], t, m, END); i, w, _, _ = ev(E, x, B[r[2]], t, m, END); print(f"  착시 확인 익절 {kt}·손절 {ks} ATR: {r[1]} 승률 {(y > 0).mean()*100:.0f}% 건당 {y.mean()*100:+.2f}% | 아무 데나 승률 {(w > 0).mean()*100:.0f}% 건당 {w.mean()*100:+.2f}%")


def ml():
    from sklearn.ensemble import HistGradientBoostingClassifier as G
    I, t, E, R, B = prep(4); c, a = I["c"], I["atr"]; j = J["syms"].index("BTCUSDT"); one = lambda x: np.repeat(x[:, [j]], c.shape[1], 1)      # noqa: E731
    F = [c / sft(c, k) - 1 for k in (1, 3, 6, 18, 42, 180)] + [(c - I[k]) / a for k in ("e20", "e50", "e200", "H20", "L20", "H55", "L55", "o")] + [I["rsi"], I["hist"] / a, I["bw"], I["v"] / I["v20"], a / c, (c - I["l"]) / (I["h"] - I["l"]), np.log(I["q"])] + [one(c / sft(c, k) - 1) for k in (6, 42)] + [one((c - I["e200"]) / a)]
    F = np.stack([x.astype("f4") for x in F], -1); print("특징", F.shape[-1], flush=True)
    for s in (1, -1):
        ok = E & np.isfinite(R[s]); tr = ok & ((t >= D("2021-01-01")) & (t < D("2024-01-01") - (HOLD + 1) * 4 * 3600))[:, None]; te = ok & (t >= D("2024-01-01"))[:, None]
        y = (R[s] > 0) & ok; m = G(max_iter=300, learning_rate=.03, max_leaf_nodes=31, min_samples_leaf=2000, l2_regularization=10, random_state=0).fit(F[tr], y[tr]); pr = np.full(c.shape, np.nan, "f4"); pr[te] = m.predict_proba(F[te])[:, 1]; ptr = m.predict_proba(F[tr])[:, 1]
        for q in (.99, .95): th = np.quantile(ptr, q); print(f"{'LONG' if s > 0 else 'SHORT'} 상위 {(1-q)*100:.0f}% (배울 때 문턱 {th:.3f}, 배운 구간 승률 {y[tr][ptr >= th].mean()*100:.0f}%)"); judge("기계 학습", te & (pr >= th), R[s], B[s], t)


if __name__ == "__main__": {"pat": pat, "ml": ml}[sys.argv[1]]()
