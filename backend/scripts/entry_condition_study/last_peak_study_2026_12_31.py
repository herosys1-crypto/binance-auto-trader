"""폭등 코인의 「마지막 고점」 가리기 (2026-12-31 사장님 MAGMA 「이젠 하락으로 갈것 같은데 이런걸 알아 내는 판단이 필요해」).

사전등록(돌리기 전 고정 · Claude가 정함)
 자료 684종목 1시간봉→4시간봉, 2021~2026-11. 폭등 = 최근 7일 저가에서 고점까지 3배 이상 · 고점은 최근 7일 최고가 · 24시간 거래대금 1천만 USDT 이상.
 세 자리(고점마다 처음 한 번):
  A 첫 꺾임 = 종가가 고점보다 15% 넘게 아래            (사장님이 1.014 에서 보신 자리)
  B 폭락 뒤 반등 = 고점에서 저가가 40% 넘게 빠진 뒤, 그 저점에서 종가가 30% 넘게 반등 (지금 MAGMA)
  C 반등 실패 = B 뒤 반등 고점이 고점의 80% 아래에서 멈추고, 종가가 반등 고점보다 12% 넘게 내려옴
 결과: 14일 안에 고점을 다시 넘나(새 고점) / 진입 다음 봉 시가 SHORT 를 7일 들고 손절(A·B +35%, C 반등 고점 2% 위)만 둔 손익 − 비용 0.14% − 실제 펀딩.
 가르는 특징(있음/없음 · 거래량은 차트처럼 코인 수): V 고점 봉 거래량이 폭등 중 최대 거래량의 절반 미만 · O 고점에서 OBV 가 새 고점이 아님 · M 고점에서 MACD 막대가 앞 최대의 80% 미만 · N 폭등 중 25% 넘는 눌림 뒤 새 고점이 이미 2번 이상.
 고르기 2021~2023 에서 자리별로 새 고점 비율을 가장 낮추는 특징 하나(40건 이상)를 정하고 2024~2026-11 로 확인.
 쓸 만함 = 확인에서 ① 새 고점 비율이 특징 없는 쪽보다 낮고 ② SHORT 평균 > 0 이고 월 묶음 90% 하한 > 0 ③ 가장 좋은 3개월 빼도 이익 ④ 40건 이상.
주문 없음 · 연구 전용."""
import os, json, sys
import numpy as np
from big_win_short_funding_lib import fund
P = os.environ["PANEL"]; J = json.load(open(P + ".json")); BIG = np.load(P, mmap_mode="r"); H4 = 14400


def bars4(j, t0):
    x = np.asarray(BIG[:, j], "f8"); n = len(x) // 4 * 4; x = x[:n].reshape(-1, 4, 5); ok = np.isfinite(x[:, :, 3]).all(1); return x[:, 0, 0], x[:, :, 1].max(1), x[:, :, 2].min(1), x[:, 3, 3], x[:, :, 4].sum(1), ok


def ema(c, n):
    a = 2 / (n + 1); o = np.empty(len(c)); v = c[0]
    for i, q in enumerate(c): v = v + a * (q - v); o[i] = v
    return o


def feats(h, l, c, q, a, p):
    """a = 폭등 시작(7일 저점) · p = 고점 봉."""
    q = q / c; d = np.sign(np.diff(c, prepend=c[0])); obv = np.cumsum(d * q); hist = (lambda m: m - ema(m, 9))(ema(c, 12) - ema(c, 26)); w = slice(a, p); n, pk, lo = 0, h[a], np.inf
    for i in range(a, p + 1):
        if h[i] > pk:
            if lo < .75 * pk: n += 1
            pk, lo = h[i], np.inf
        else: lo = min(lo, l[i])
    return dict(V=q[p] < .5 * q[a:p + 1].max(), O=p > a and obv[p] < obv[w].max(), M=p > a and hist[p] < .8 * hist[w].max(), N=n >= 2)


def scan(o, h, l, c, q, ok, live=False):
    out = []; n = len(c); seen = {}; i = 60
    r7l = np.array([np.nan] * 42 + [l[k - 42:k + 1].min() for k in range(42, n)]); r7h = np.array([np.nan] * 42 + [h[k - 42:k + 1].max() for k in range(42, n)]); cand = np.where((r7h >= 3 * r7l * .999))[0]
    for i in cand:
        if i < 60 or q[i - 5:i + 1].sum() < 1e7 or not ok[i - 48:i + 1].all(): continue
        s = max(0, i - 42); p = s + int(np.argmax(h[s:i + 1])); a = max(0, p - 42) + int(np.argmin(l[max(0, p - 42):p + 1]))
        if h[p] < 3 * l[a] or i == p: continue
        S = seen.setdefault(p, {}); lo = l[p + 1:i + 1].min(); k = p + 1 + int(np.argmin(l[p + 1:i + 1]))
        def add(z, st):
            if z not in S: S[z] = 1; out.append((z, i, p, a, st))
        if c[i] < .85 * h[p]: add("A", None)
        if lo < .6 * h[p] and c[i] > 1.3 * lo and i > k: add("B", None)
        if "B" in S and i > k:
            hh = h[k + 1:i + 1].max() if i > k else 0
            if 1.3 * lo < hh < .8 * h[p] and c[i] < .88 * hh: add("C", hh * 1.02)
    return out


def main():
    t0 = J["t0"] * 3600; R = []
    for j, s in enumerate(J["syms"]):
        o, h, l, c, q, ok = bars4(j, t0)
        if ok.sum() < 200: continue
        f = np.where(ok)[0]; a0, z0 = f[0], f[-1] + 1; o, h, l, c, q, ok = (x[a0:z0] for x in (o, h, l, c, q, ok)); t = t0 + (np.arange(a0, z0)) * H4
        for x in (o, h, l, c): 
            m = ~np.isfinite(x); x[m] = np.nan
        ff = np.maximum.accumulate(np.where(np.isfinite(c), np.arange(len(c)), 0)); g = c[ff]; o, h, l, c = (np.where(np.isfinite(x), x, g) for x in (o, h, l, c)); q = np.nan_to_num(q); ev = scan(o, h, l, c, q, ok)
        if not ev: continue
        kf, rf = fund(s)
        for z, i, p, a, st in ev:
            if i + 1 >= len(c) or t[i] < 1609459200 or t[i] >= 1796083200 - 14 * 86400: continue
            e = o[i + 1]; st = e * 1.35 if st is None else st; w = slice(i + 1, min(len(c), i + 85)); nh = bool((h[w] > h[p]).any()); x7 = min(len(c) - 1, i + 42); r = None
            if st <= e: continue
            for k in range(i + 1, x7 + 1):
                if h[k] >= st: r = -(max(st, o[k]) / e - 1); break
            if r is None: k = x7; r = -(c[k] / e - 1)
            fd = 0.
            if len(kf): u, v = np.searchsorted(kf, [t[i + 1] // 3600 + 1, t[k] // 3600 + 5]); fd = rf[u:v].sum()
            R.append((z, t[i], s, nh, r - .0014 + fd, h[p] / l[a], feats(h, l, c, q, a, p), l[i + 1:x7 + 1].min() / e - 1))
    rng = np.random.default_rng(1)
    def line(tag, X):
        if len(X) < 8: print(f"   {tag:16s} {len(X)}건"); return
        r = np.array([x[4] for x in X]); m = np.array([int(x[1] // 2629800) for x in X]); u, z = np.unique(m, return_inverse=True); A, B = np.bincount(z, r), np.bincount(z); ix = rng.integers(0, len(u), (3000, len(u))); lo = np.quantile(A[ix].sum(1) / B[ix].sum(1), .05); keep = ~np.isin(z, np.argsort(-A)[:3])
        print(f"   {tag:16s} {len(X):4d}건 새 고점 {np.mean([x[3] for x in X])*100:3.0f}% · SHORT 승률 {(r>0).mean()*100:3.0f}% 평균 {r.mean()*100:+5.1f}% (하한 {lo*100:+5.1f}) 3개월 빼면 {r[keep].mean()*100 if keep.any() else 0:+5.1f}% · 7일 최저 중앙 {np.median([x[7] for x in X])*100:+.0f}%")
    S1 = 1704067200
    for big in (3, 5):
        for z in "ABC":
            X = [x for x in R if x[0] == z and x[5] >= big]; print(f"== {big}배 이상 폭등 · 자리 {z}")
            for nm, Y in (("고르기 21~23", [x for x in X if x[1] < S1]), ("확인 24~26", [x for x in X if x[1] >= S1])):
                print("  ", nm); line("전체", Y)
                for k in "VOMN": line(f"{k} 있음", [x for x in Y if x[6][k]]); line(f"{k} 없음", [x for x in Y if not x[6][k]])


if __name__ == "__main__": main()
