"""12/16 사장님 「1H 거래량 폭발 규칙도 시험해줘」 — Fix 560(4H 거래량 폭발 윗꼬리 SHORT)을 1시간봉에 그대로 옮겨 시험. 연구 전용(주문 없음).
신호(1H): 거래량 ≥ 직전 30봉 중앙값 ×VX · 고가 ≥ 볼밴(20,2) 상단 ×(1+BB) · 윗꼬리(고가/max(시가,종가)−1) ≥ WK · RSI6 ≥ RS.
진입 2가지(다음 봉 시가 / 다음 봉 종가 < 신호 종가 뒤 시가) · 손절 = 신호 봉 고가 ×(1+buf) · 익절 고정 · 기한 · 2배 · 증거금 1,000 · 왕복 0.2% · 펀딩비 뺌 · 한 종목 한 포지션.
대조 = 같은 시각 아무 코인 3개 SHORT(같은 손절 거리·익절·기한). 「만든 기간」 2026-06-06~ / 「안 본 기간」 그 전. 4H 규칙(Fix 560) 신호와 겹침도 셈.
실행: 이 폴더에서 `python vol_spike_wick_1h_study_2026_12_16.py` (cache_1h_old·cache_1h_all 필요)."""
import json, glob, os, numpy as np
from numpy.lib.stride_tricks import sliding_window_view as swv
H = 3_600_000; H4 = 4 * H; DAY = 86_400_000; SPLIT = 1780704000000  # 2026-06-06 UTC


def load(s):
    r = []
    for d in ("cache_1h_old", "cache_1h_all"):
        p = f"{d}/{s}.json"
        if os.path.exists(p): r += json.load(open(p))
    m = {int(x[0]): [float(y) for y in x[1:6]] for x in r}
    t = sorted(m); return np.array(t, dtype=np.int64), np.array([m[k] for k in t])


def rsi6(c):
    d = np.diff(c, prepend=c[0]); g = np.where(d > 0, d, 0.); l = np.where(d < 0, -d, 0.)
    ag = np.zeros_like(c); al = np.zeros_like(c)
    for i in range(1, len(c)): ag[i] = (ag[i-1]*5 + g[i]) / 6; al[i] = (al[i-1]*5 + l[i]) / 6
    return 100 - 100 / (1 + ag / np.maximum(al, 1e-12))


def feats(a):
    """i ≥ 40 인 봉마다 (거래량/직전30 중앙값, 고가/상단, 윗꼬리, RSI6). 앞 40봉은 NaN."""
    o, h, l, c, v = a.T; n = len(c); F = np.full((n, 4), np.nan)
    if n < 60: return F
    med = np.median(swv(v, 30), axis=1)           # med[j] = median(v[j:j+30]) → 봉 i 의 직전 30 = med[i-30]
    w = swv(c, 20); up = w.mean(1) + 2 * w.std(1)   # up[j] = 봉 j+19 까지의 상단
    i = np.arange(40, n)
    F[i, 0] = v[i] / np.maximum(med[i - 30], 1e-12)
    F[i, 1] = h[i] / up[i - 19]
    F[i, 2] = h[i] / np.maximum(o[i], c[i]) - 1
    F[i, 3] = rsi6(c)[i]
    return F


def to4h(t, a):
    k = t // H4; out_t, out = [], []; i = 0
    while i < len(t):
        j = i
        while j < len(t) and k[j] == k[i]: j += 1
        if j - i == 4:
            b = a[i:j]; out_t.append(int(k[i] * H4)); out.append([b[0, 0], b[:, 1].max(), b[:, 2].min(), b[-1, 3], b[:, 4].sum()])
        i = j
    return np.array(out_t, dtype=np.int64), np.array(out)


def sim(t1, a1, k, ep, sl, tp, days, lev=2):
    """진입 봉 k(시가 진입)부터 1H 봉으로: 기한 → 시가 · 손절 먼저(보수) · 익절. 끝까지 못 가면 None."""
    end = t1[k] + days * DAY; e = np.searchsorted(t1, end)
    if e >= len(t1): return None
    h = a1[k:e, 1] >= sl; l = a1[k:e, 2] <= tp
    ih = np.argmax(h) if h.any() else 10**9; il = np.argmax(l) if l.any() else 10**9
    if ih == 10**9 and il == 10**9: px, j = a1[e, 0], e
    elif ih <= il: j = k + ih; px = max(a1[j, 0], sl)
    else: j = k + il; px = min(a1[j, 0], tp)
    return ((ep - px) / ep * lev * 100 - 0.2 * lev) * 10, int(t1[j])


def st(v):
    if not v: return "   0건"
    a = np.array(v); w = a[a > 0]; ls = a[a <= 0]; cum = np.cumsum(a); dd = (cum - np.maximum.accumulate(np.concatenate([[0], cum]))[1:]).min()
    return f"{len(a):5d}건 승 {len(w)/len(a)*100:4.1f}% 합 {a.sum():+9,.0f} 건당 {a.mean():+6.1f} 최악 {a.min():+6.0f} 낙폭 {dd:+8,.0f}"


if __name__ == "__main__":
    syms = sorted(set(os.path.basename(p)[:-5] for d in ("cache_1h_all", "cache_1h_old") for p in glob.glob(f"{d}/*.json")))
    D = {}
    for s in syms:
        t1, a1 = load(s)
        if len(t1) < 500: continue
        t4, b4 = to4h(t1, a1)
        F4 = feats(b4); s4 = set(int(t4[i]) for i in np.where((F4[:, 0] >= 15) & (F4[:, 1] >= 1.04) & (F4[:, 2] >= .04) & (F4[:, 3] >= 70))[0])
        D[s] = (t1, a1, feats(a1), s4, {int(x): i for i, x in enumerate(t1)})
    KEYS = np.array(sorted(D)); print("종목", len(D), "· 1H 봉", sum(len(z[0]) for z in D.values()), flush=True)
    GRID = [(15, .04, .04, 70), (10, .02, .03, 70), (20, .04, .04, 75), (15, .02, .02, 70), (30, .04, .04, 70)]
    EXITS = [(.02, .05, 3), (.02, .10, 3), (.05, .10, 10), (.05, .15, 10)]
    for VX, BB, WK, RS in GRID:
        sig = {s: np.where((z[2][:, 0] >= VX) & (z[2][:, 1] >= 1 + BB) & (z[2][:, 2] >= WK) & (z[2][:, 3] >= RS))[0] for s, z in D.items()}
        n = sum(map(len, sig.values()))
        ov = sum(1 for s, ii in sig.items() for i in ii if int(D[s][0][i]) // H4 * H4 in D[s][3])
        print(f"\n### 1H 거래량 ×{VX} · 상단 +{BB:.0%} · 윗꼬리 {WK:.0%} · RSI6 ≥{RS} — 신호 {n:,} · 같은 4H 봉에 4H 신호(Fix 560) {ov:,} ({ov/max(n,1)*100:.0f}%)", flush=True)
        for ent in ("다음 봉 시가", "확인 진입"):
            for buf, tpp, days in EXITS:
                R = {"만든": [], "안 본": []}; Q = {"만든": [], "안 본": []}; N4 = {"만든": [], "안 본": []}; rng = np.random.default_rng(7)
                for s, ii in sig.items():
                    t1, a1, _, s4, idx = D[s]; busy = 0
                    for i in ii:
                        if ent == "다음 봉 시가": k = i + 1
                        else:
                            if i + 2 >= len(a1) or a1[i+1, 3] >= a1[i, 3]: continue
                            k = i + 2
                        if k >= len(a1) or t1[k] - t1[i] > (k - i) * H: continue      # 빈 봉 건너뜀
                        et = int(t1[k])
                        if et < busy: continue
                        ep = a1[k, 0]; sl = a1[i, 1] * (1 + buf)
                        if ep >= sl: continue
                        x = sim(t1, a1, k, ep, sl, ep * (1 - tpp), days)
                        if x is None: continue
                        busy = x[1]; g = "만든" if et >= SPLIT else "안 본"; R[g].append(x[0])
                        if int(t1[i]) // H4 * H4 not in s4: N4[g].append(x[0])
                        for s2 in rng.choice(KEYS, 3, replace=False):
                            if s2 == s: continue
                            u1, b1, _, _, ix2 = D[s2]; q = ix2.get(et)
                            if q is None: continue
                            e2 = b1[q, 0]; y = sim(u1, b1, q, e2, e2 * sl / ep, e2 * (1 - tpp), days)
                            if y: Q[g].append(y[0])
                tag = f"{ent} 손절 고가+{buf:.0%} 익절 −{tpp:.0%} {days}일"
                print(f"  {tag:28s} | 만든 {st(R['만든'])} | 안 본 {st(R['안 본'])}", flush=True)
                print(f"  {'  └ 대조(같은 시각 아무 코인)':28s} | 만든 {st(Q['만든'])} | 안 본 {st(Q['안 본'])}", flush=True)
                print(f"  {'  └ 4H 신호 없는 것만':28s} | 만든 {st(N4['만든'])} | 안 본 {st(N4['안 본'])}", flush=True)
