"""밖에서 찾은 도구의 규칙이 우리 자료에서 통하나 (2027-01-01 사장님 「이것들도 활용할수 있게 만들어줘」).

사전등록(돌리기 전 고정 · 숫자는 원본 그대로, 원본에 없는 것만 Claude가 정함). 684종목 1시간봉 2021~2026-11, 24시간 거래대금 1천만 이상, 상장 60일 이상, 비용 0.2%+펀딩비, 다음 1시간봉 시가 진입, 겹침 없음.
 A 낮거래(Binance Day Trader Skill 점검표, 1시간봉): 종가가 앞 20봉 끝을 넘음·넘은 폭 2% 이하·4시간 종가>EMA20>EMA50·거래량 1.2배↑·RSI14 75 미만·펀딩 +0.05% 미만(SHORT 거울).
   청산 = 손절 2ATR(원본은 「논리적 손절」이라 Claude가 정함), 1.5R 절반+본전, 2.5R 나머지, 24봉.
 B AI봇(binance-futures-ai-bot, 4시간봉, Claude 확인 단계 제외): ADX≥20·효율비≥0.20 관문 뒤 12점 점수 8점 이상. 청산 = 손절 1.5ATR·익절 4.5ATR·48시간.
 범위 전체 / 대형(24시간 3억↑) / 사장님 단계 3배↑. 2규칙×2방향×3범위=12칸. 고르기 2021~23(100건↑·하한>0), 확인 2024~26(평균·하한·5주 빼고·5종목 빼고 모두>0) = 통과.
 C 거르기: 두 도구의 조건 8개가 실거래 1,551건에서 도움이 됐나 — 충족 − 미충족 24시간 수익 차이가 앞 2/3·뒤 1/3 에서 모두 +1%p 이상이면 「참고」. 단독 진입 근거로는 쓰지 않음.
 고래 쏠림(whale.py·TraderSpy 의 계정 비율·미결제약정)은 whale_flow_study_2026_12_30 에서 이미 탈락 → 다시 시험하지 않음. 주문 없음."""
import os, json, sys
import numpy as np
from concurrent.futures import ProcessPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from numpy.lib.stride_tricks import sliding_window_view as sw
from big_win_short_funding_lib import fund
from chart_shapes_study_2027_01_01 import stat
P = os.environ["PANEL"]; S = os.environ["OUTDIR"]; J = json.load(open(P + ".json")); T0 = J["t0"]


def ew(x, a):
    y = np.empty(len(x)); e = x[0]; 
    for i, v in enumerate(x.tolist()): e += a * (v - e); y[i] = e
    return y
def ema(x, n): return ew(x, 2 / (n + 1))
def roll(x, n, f): y = np.full(len(x), np.nan); y[n - 1:] = f(sw(x, n)); return y
mean = lambda w: w.mean(1)
def atr(h, l, c): p = np.r_[c[0], c[:-1]]; return ew(np.maximum(h - l, np.maximum(abs(h - p), abs(l - p))), 1 / 14)
def rsi(c): d = np.diff(c, prepend=c[0]); u, v = ew(np.maximum(d, 0), 1 / 14), ew(np.maximum(-d, 0), 1 / 14); return 100 * u / np.maximum(u + v, 1e-12)


def bot(h, l, c, v):
    """4시간봉 지표 dict + (LONG 점수, SHORT 점수)"""
    n = len(c); e9, e21, e50, e200 = (ema(c, k) for k in (9, 21, 50, 200)); m = ema(c, 12) - ema(c, 26); H = m - ema(m, 9); r = rsi(c); a = atr(h, l, c)
    up, dn = np.diff(h, prepend=h[0]), -np.diff(l, prepend=l[0]); pd, md = np.where((up > dn) & (up > 0), up, 0), np.where((dn > up) & (dn > 0), dn, 0); pi, mi = ew(pd, 1 / 14) / np.maximum(a, 1e-12), ew(md, 1 / 14) / np.maximum(a, 1e-12)
    adx = ew(100 * abs(pi - mi) / np.maximum(pi + mi, 1e-12), 1 / 14); er = np.full(n, np.nan); ab = abs(np.diff(c, prepend=c[0])); er[20:] = abs(c[20:] - c[:-20]) / np.maximum(roll(ab, 20, lambda w: w.sum(1))[20:], 1e-12)
    m20, s20 = roll(c, 20, mean), roll(c, 20, lambda w: w.std(1, ddof=1)); bb = (c - m20 + 2 * s20) / np.maximum(4 * s20, 1e-12); z = (c - roll(c, 50, mean)) / np.maximum(roll(c, 50, lambda w: w.std(1, ddof=1)), 1e-12); vr = v / np.maximum(roll(v, 20, mean), 1e-12); th = c * 1e-4
    mid = (bb >= .25) & (bb <= .7); cm = mid * 1 + (vr > 1.4) + (er > .4)
    L = 3 * ((c > e9) & (e9 > e21) & (e21 > e50)) + (c > e200) + 2 * (H > th) + ((r >= 40) & (r <= 55)) - 2 * (r > 68) - 2 * (bb > .9) + (pi > mi) + ((z >= -1.5) & (z <= -.2)) - 2 * (z > 2) + cm
    X = 3 * ((c < e9) & (e9 < e21) & (e21 < e50)) + (c <= e200) + 2 * (H < -th) + ((r >= 45) & (r <= 60) & ~((r >= 40) & (r <= 55))) - 2 * (r < 32) - 2 * (bb < .1) + (pi <= mi) + ((z >= .2) & (z <= 1.5)) - 2 * (z < -2) + cm
    return dict(adx=adx, er=er, z=z, vr=vr, rsi=r, atr=a), L, X


def job(j):
    x = np.asarray(np.load(P, mmap_mode="r")[:, j], "f8"); f = np.where(np.isfinite(x[:, 3]))[0]; off = -T0 % 24
    if len(f) < 24 * 62: return []
    a0 = max(0, -(-(f[0] - off) // 24) * 24 + off); x = x[a0:f[-1] + 1]; n = len(x) // 24 * 24; x = x[:n]; o, h, l, c, q = x.T; bad = ~np.isfinite(c)
    if not n or bad[0]: return []
    c = c[np.maximum.accumulate(np.where(bad, 0, np.arange(n)))]; o, h, l = (np.where(bad, c, z) for z in (o, h, l)); q = np.nan_to_num(q); q24 = roll(q, 24, lambda w: w.sum(1))
    mu = np.full(n, np.nan); mu[719:] = roll(h, 168, lambda w: w.max(1))[719:] / roll(l, 720, lambda w: w.min(1))[719:]
    kf, rf = fund(J["syms"][j]); cf = np.r_[0, np.cumsum(rf)] if len(kf) else None; fr = np.zeros(n)
    if len(kf): k = np.searchsorted(kf, T0 + a0 + np.arange(n) + 1, "right") - 1; fr = np.where(k >= 0, rf[np.maximum(k, 0)], 0)
    H4, L4, C4, V4 = h.reshape(-1, 4).max(1), l.reshape(-1, 4).min(1), c[3::4], (q / c).reshape(-1, 4).sum(1); g, BL, BS = bot(H4, L4, C4, V4); gate = (g["adx"] >= 20) & (g["er"] >= .2); e20, e50 = ema(C4, 20), ema(C4, 50)
    i4 = np.maximum((np.arange(n) + 1) // 4 - 1, 0); A1, R1 = atr(h, l, c), rsi(c); vq = q / np.maximum(np.r_[np.nan, roll(q, 20, mean)[:-1]], 1e-9); hi = np.r_[np.nan, roll(h, 20, lambda w: w.max(1))[:-1]]; lo = np.r_[np.nan, roll(l, 20, lambda w: w.min(1))[:-1]]; out = []
    def exits(e, s, a, k1, parts, hz):
        """parts=[(목표 R, 몫)], 첫 목표 뒤 손절=본전(목표가 둘일 때)"""
        p = o[e]; R = k1 * a; st = p - s * R; left = 1.; tot = 0.; pi = 0
        for t in range(e, min(e + hz, n)):
            w = l[t] if s > 0 else h[t]; u = h[t] if s > 0 else l[t]
            if s * (w - st) <= 0: x_ = o[t] if s * (o[t] - st) < 0 else st; return tot + left * s * (x_ / p - 1), t
            while pi < len(parts) and s * (u - (p + s * parts[pi][0] * R)) >= 0:
                tot += parts[pi][1] * parts[pi][0] * R / p; left -= parts[pi][1]; pi += 1; st = p
            if left < 1e-9: return tot, t
        return tot + left * s * (c[t] / p - 1), t
    for s in (1, -1):
        tr = s * (c[3::4] - e20) > 0; tr &= s * (e20 - e50) > 0; lv = hi if s > 0 else lo
        A = (s * (c - lv) > 0) & (abs(c / lv - 1) <= .02) & tr[i4] & (vq >= 1.2) & ((R1 < 75) if s > 0 else (R1 > 25)) & (s * fr < .0005)
        b = gate & ((BL >= 8) & (BL > BS) if s > 0 else (BS >= 8) & (BS > BL))
        for rule, E in ((0, np.flatnonzero(A) + 1), (1, (np.flatnonzero(b) + 1) * 4)):
            free = 0
            for e in E.tolist():
                if e < 1440 or e < free or e + 1 >= n or not q24[e - 1] >= 1e7 or bad[e - 1] or bad[e]: continue
                a = A1[e - 1] if rule == 0 else g["atr"][e // 4 - 1]; r, t = exits(e, s, a, *((2., [(1.5, .5), (2.5, .5)], 24) if rule == 0 else (1.5, [(3., 1.)], 48))); r -= .002
                if cf is not None: x1, x2 = np.searchsorted(kf, [T0 + a0 + e + 1, T0 + a0 + t + 1]); r -= s * (cf[x2] - cf[x1])
                free = t + 1; out.append((rule, s, mu[e - 1], j, (T0 + a0 + e) * 3600, r, float(r > 0), q24[e - 1]))
    return out


def real():
    import all_trades_chart_study_2027_01_01 as AT
    T = json.load(open(S + "/tr.json")); last = {}; R = []
    for x in sorted(T, key=lambda z: z[3]):
        p = f"{S}/trk/{x[0]}.npz"
        if x[15] or not os.path.exists(p) or x[3] - last.get((x[1], x[2]), 0) < 21600: continue
        z = np.load(p); t = x[3] * 1000; m, hh = z["m15"], z["h1"]
        if len(m) < 340 or len(hh) < 60: continue
        last[x[1], x[2]] = x[3]; s = 1 if x[2] == "LONG" else -1; fu = m[m[:, 0] + 900000 > t]; e = x[5]; b = hh[hh[:, 0] + 3600000 <= t]; f4 = AT.h4(b)
        if len(fu) < 98 or not e or abs(fu[0, 1] / e - 1) > .1 or len(f4) < 55: continue
        g, _, _ = bot(*f4[:, 2:6].T); c1, c4 = b[:, 4], f4[:, 4]; al = lambda c: s * (c[-1] - ema(c, 20)[-1]) > 0 and s * (ema(c, 20)[-1] - ema(c, 50)[-1]) > 0; kf, rf = fund(x[1]); k = np.searchsorted(kf, x[3] // 3600, "right") - 1 if len(kf) else -1
        fv = s * rf[k] < .0005 if k >= 0 and x[3] // 3600 - kf[k] <= 9 else np.nan; z4 = g["z"][-1] * s
        R.append([x[3], s, 100 * (s * (fu[96, 4] / e - 1) - .002), al(c4) and al(c1), fv, b[-1, 5] >= 1.2 * b[-21:-1, 5].mean(), g["adx"][-1] >= 20, g["er"][-1] >= .2, s * (c1[-1] / c1[-25] - 1) <= .08, (rsi(c1)[-1] < 75) if s > 0 else (rsi(c1)[-1] > 25), -1.5 <= z4 <= -.2])
    R = np.array(R, "f8"); print(f"\n== C 거르기 · 실거래 {len(R)}건 (충족 − 미충족, 24시간 %p · 앞 2/3 → 뒤 1/3)")
    for nm, s in (("SHORT", -1), ("LONG", 1)):
        X = R[R[:, 1] == s]; fst = X[:, 0] < X[int(len(X) * 2 / 3), 0]
        for i, lab in enumerate(("4시간·1시간 EMA 정렬", "펀딩 쏠림 아님", "거래량 1.2배↑", "ADX 20↑", "효율비 0.2↑", "24시간 8% 추격 아님", "RSI14 극단 아님", "z 되돌림 자리")):
            v = X[:, 3 + i]; w = []
            for k in (fst, ~fst): a, b = X[k & (v == 1), 2], X[k & (v == 0), 2]; w.append((a.mean() - b.mean() if min(len(a), len(b)) >= 15 else np.nan, a.mean() if len(a) else np.nan, len(a), len(b)))
            print(f"  {'★참고' if min(w[0][0], w[1][0]) >= 1 else '     '} {nm} {lab}: " + " → ".join(f"{d:+.2f}%p (충족 {a:+.2f}% {n}건 / 미충족 {k}건)" for d, a, n, k in w))


def main():
    with ProcessPoolExecutor(6) as ex: R = np.array([y for x in ex.map(job, range(len(J["syms"])), chunksize=6) for y in x], "f8")
    R = R[(R[:, 4] >= 1609459200) & (R[:, 4] < 1796083200)]; rng = np.random.default_rng(5); ok = np_ = 0
    sh = lambda q: "  -" if q is None else f"{q[0]:6d}건 {q[1]:+6.2f}% 하한{q[2]:+6.2f} 5주빼면{q[3]:+6.2f} 5종목빼면{q[4]:+6.2f} 이김{q[5]:.0f}%"
    for ru, nm in enumerate(("A 낮거래 점검표", "B AI봇 점수")):
        for s in (1, -1):
            for un, mk in (("전체", R[:, 7] > 0), ("대형", R[:, 7] >= 3e8), ("3배↑", R[:, 2] >= 3)):
                X = R[mk & (R[:, 0] == ru) & (R[:, 1] == s)]; a, b = stat(X[X[:, 4] < 1704067200], rng), stat(X[X[:, 4] >= 1704067200], rng); pk = a and a[0] >= 100 and a[2] > 0; y = pk and b and min(b[1:5]) > 0; np_ += bool(pk); ok += bool(y)
                print("★통과" if y else "고름 " if pk else "     ", nm, "LONG " if s > 0 else "SHORT", un, "|", sh(a), "|", sh(b))
    print(f"고른 칸 {np_} → 통과 {ok}"); real()


if __name__ == "__main__": main()
