"""사장님 12/15 2ZUSDT 차트 표시 자리(8/12·8/14·9/26·11/26~28)로 만든 「거래량 폭발 + 볼밴 상단 뚫은 윗꼬리 + RSI 과열」 4H SHORT — 연구 전용(주문 없음).
2Z 표시 자리 공통점(4H): 거래량 = 직전 30봉 중앙값 15배 이상 · 고가가 볼밴(20,2) 상단을 4%↑ 뚫음 · 윗꼬리 4%↑ · RSI6 ≥ 70.
모든 코인 1시간봉(cache_1h_old + cache_1h_all)을 4H 로 묶어 신호 → 진입 2가지(다음 봉 시가 / 다음 봉이 신호 봉 종가 아래로 마감한 뒤 시가)
→ 청산은 1시간봉: 손절 = 신호 봉 고가 ×(1+buf) · 익절 고정 · 기한 10일 · 2배 · 증거금 1,000 · 왕복 0.2% · 펀딩비 뺌 · 한 종목 한 포지션.
자료 구분: 「만든 기간」 2026-06-06~ (2Z 표시 자리가 있는 기간) / 「안 본 기간」 2024-12~2026-06-05."""
import json, glob, os, sys, numpy as np
H = 3_600_000; H4 = 4 * H; SPLIT = 1780704000000  # 2026-06-06 UTC
def load(s):
    r = []
    for d in ("cache_1h_old", "cache_1h_all"):
        p = f"{d}/{s}.json"
        if os.path.exists(p): r += json.load(open(p))
    m = {}
    for x in r: m[int(x[0])] = [float(y) for y in x[1:6]]
    t = sorted(m); return np.array(t, dtype=np.int64), np.array([m[k] for k in t])
def to4h(t, a):
    k = t // H4; out_t, out = [], []
    i = 0
    while i < len(t):
        j = i
        while j < len(t) and k[j] == k[i]: j += 1
        if j - i == 4:
            b = a[i:j]; out_t.append(int(k[i] * H4)); out.append([b[0, 0], b[:, 1].max(), b[:, 2].min(), b[-1, 3], b[:, 4].sum()])
        i = j
    return np.array(out_t, dtype=np.int64), np.array(out)
def rsi6(c):
    d = np.diff(c, prepend=c[0]); g = np.where(d > 0, d, 0.); l = np.where(d < 0, -d, 0.); ag = np.zeros_like(c); al = np.zeros_like(c)
    for i in range(1, len(c)): ag[i] = (ag[i-1]*5 + g[i]) / 6; al[i] = (al[i-1]*5 + l[i]) / 6
    return 100 - 100 / (1 + ag / np.maximum(al, 1e-12))
def signals(t4, b, VX, BB, WK, RS):
    o, h, l, c, v = b.T; r = rsi6(c); out = []
    for i in range(40, len(c) - 1):
        w = c[i-19:i+1]; up = w.mean() + 2 * w.std()
        if v[i] >= VX * np.median(v[i-30:i]) and h[i] >= up * (1 + BB) and h[i] / max(o[i], c[i]) - 1 >= WK and r[i] >= RS:
            out.append(i)
    return out
def sim(t1, a1, et, ep, sl, tp, lev=2, days=10):
    k = np.searchsorted(t1, et); end = et + days * 86_400_000
    for j in range(k, len(t1)):
        if t1[j] >= end: px = a1[j, 0]; break
        o, h, l = a1[j, 0], a1[j, 1], a1[j, 2]
        if h >= sl: px = max(o, sl); break
        if l <= tp: px = min(o, tp); break
    else: return None
    return ((ep - px) / ep * lev * 100 - 0.2 * lev) * 10, int(t1[j])
def st(v):
    if not v: return "0건"
    a = np.array(v); w = a[a > 0]; ls = a[a <= 0]; cum = np.cumsum(a); dd = (cum - np.maximum.accumulate(np.concatenate([[0], cum]))[1:]).min()
    return f"{len(a):4d}건 승 {len(w)/len(a)*100:4.1f}% 평균이익 {w.mean() if len(w) else 0:+5.0f} 평균손실 {ls.mean() if len(ls) else 0:+5.0f} 합 {a.sum():+8,.0f} 건당 {a.mean():+5.1f} 최악 {a.min():+5.0f} 낙폭 {dd:+7,.0f}"
if __name__ == "__main__":
    syms = sorted(os.path.basename(p)[:-5] for p in glob.glob("cache_1h_all/*.json")) + sorted(set(os.path.basename(p)[:-5] for p in glob.glob("cache_1h_old/*.json")) - set(os.path.basename(p)[:-5] for p in glob.glob("cache_1h_all/*.json")))
    D = {}
    for s in syms:
        t1, a1 = load(s)
        if len(t1) < 500: continue
        D[s] = (t1, a1, *to4h(t1, a1))
    print("종목", len(D), flush=True); KEYS = np.array(sorted(D))
    GRID = [(15, .04, .04, 70), (10, .04, .04, 70), (15, .02, .03, 70), (20, .04, .04, 75), (15, .0, .04, 70)]
    for VX, BB, WK, RS in GRID:
        sig = {s: signals(z[2], z[3], VX, BB, WK, RS) for s, z in D.items()}
        n = sum(map(len, sig.values()))
        print(f"\n### 거래량 ×{VX} · 상단 +{BB:.0%} · 윗꼬리 {WK:.0%} · RSI6 ≥{RS} — 신호 {n}", flush=True)
        for ent in ("다음 봉 시가", "확인(다음 봉 종가<신호 종가)"):
            for buf, tpp in ((.02, .10), (.02, .15), (.05, .15), (.02, .25)):
                R = {"만든": [], "안 본": []}; z2 = []; Q = {"만든": [], "안 본": []}; rng = np.random.default_rng(7)
                for s, ii in sig.items():
                    t1, a1, t4, b = D[s]; busy = 0
                    for i in ii:
                        if ent.startswith("다음"): k = i + 1
                        else:
                            if i + 2 >= len(b) or b[i+1, 3] >= b[i, 3]: continue
                            k = i + 2
                        et = int(t4[k]); 
                        if et < busy or k >= len(b): continue
                        ep = b[k, 0]; sl = b[i, 1] * (1 + buf)
                        if ep >= sl: continue
                        x = sim(t1, a1, et, ep, sl, ep * (1 - tpp))
                        if x is None: continue
                        busy = x[1]; R["만든" if et >= SPLIT else "안 본"].append(x[0])
                        for s2 in rng.choice(KEYS, 3, replace=False):   # 대조: 같은 시각 아무 코인 SHORT · 같은 손절 거리·익절
                            u1, b1, u4, c4 = D[s2]; q = np.searchsorted(u4, et)
                            if s2 == s or q >= len(u4) or u4[q] != et: continue
                            e2 = c4[q, 0]; y = sim(u1, b1, et, e2, e2 * sl / ep, e2 * (1 - tpp))
                            if y: Q["만든" if et >= SPLIT else "안 본"].append(y[0])
                        if s == "2ZUSDT": z2.append(f"{x[0]:+.0f}")
                print(f"  {ent:22s} 손절 고가+{buf:.0%} 익절 −{tpp:.0%} | 만든 {st(R['만든'])} | 안 본 {st(R['안 본'])} | 2Z {' '.join(z2)}", flush=True)
                print(f"  {'   └ 대조(같은 시각 아무 코인)':22s} {'':22s} | 만든 {st(Q['만든'])} | 안 본 {st(Q['안 본'])}", flush=True)
