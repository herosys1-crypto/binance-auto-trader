"""범위를 점점 좁히며 진입 + 손절·익절 정하기 (2026-12-31 사장님 「점점 줄려서 만들과 각각의 범위안에 들어오면 포지션 진입하는 로직과 손적 익절을 정해서」).
사전등록(돌리기 전 고정 · Claude가 정함). 급등·급락 647종목 구간, 15분마다. 지표 5 = 볼밴 위치·RSI6·CCI·MACD 막대(가격 %)·빠른 선(가격 %).
 범위 M = MAGMA 여섯 순간의 두 자리 최소~최대 ±5·3·1·0% / W = 2021~23 실제 최고점·최저점(앞뒤 8시간 끝 · 앞뒤 24시간 10% 이상) 가격 끝 봉의 가운데 80·60·40·20%. 들어온 지표 수 5개 모두 / 4개 이상.
 다음 15분봉 시가 진입 · 손절 3·5·8·12% × 익절 손절의 1·2·3배 · 최장 48시간 · 같은 봉이면 손절 · 왕복 0.2% + 실제 펀딩 · 한 종목에 하나.
 고르기 2021~23: 100건 이상 · 월 묶음 하한 1등을 (범위 종류 × 방향)마다 하나 → 확인 2024~26(다섯 기준은 pump_crash_extremes 의 judge). 주문 없음. 실행: feat | run"""
import concurrent.futures as cf, json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pump_crash_extremes_study_2026_12_31 as E
O, Q, M, PS = E.O, E.Q, E.M, E.PS; ema, roll = E.ema, E.roll; D = os.path.join(Q.OUT, "shr"); SL, TP = (.03, .05, .08, .12), (1, 2, 3); PW = (80, 60, 40, 20); PM = (5, 3, 1, 0); MO = ("CCI끝", "RSI끝", "볼밴끝", "가격끝", "막대끝", "빠른선끝"); BX = os.path.join(Q.OUT, "shr_box.json")


def base(s):
    v = PS.WIN.get(s, []) + E.C60.get(s, []); P = [np.load(p) for m in PS.months(v) if os.path.exists(p := os.path.join(M.C15, f"{s}-{m}.npy"))]
    if not P: return
    r = np.concatenate(P); r = r[np.argsort(r[:, 0])]; tt = (r[:, 0] / 1000).astype("i8"); cut = np.r_[0, np.where(np.diff(tt) != 900)[0] + 1, len(tt)]
    for a, b in zip(cut, cut[1:]):
        if b - a < 1200: continue
        t = tt[a:b]; o, h, l, c = r[a:b, 1:5].T; iu = np.zeros(b - a, bool)
        for x, y in v: iu |= (t >= x) & (t < y)
        yield t, o, h, l, c, ind(h, l, c), iu


def ind(h, l, c):
    d = np.diff(c, prepend=c[0]); r6 = 100 - 100 / (1 + ema(np.maximum(d, 0), 11) / np.maximum(ema(np.maximum(-d, 0), 11), 1e-15)); m = ema(c, 12) - ema(c, 26); hs = m - ema(m, 9); mb, sd = roll(c, 20, np.mean, np.nan), roll(c, 20, np.std, np.nan); tp = (h + l + c) / 3; w = O.SW(tp, 9)
    return np.c_[100 * (c - mb + 2 * sd) / np.maximum(4 * sd, 1e-15), r6, np.r_[np.zeros(8), (w[:, -1] - w.mean(1)) / np.maximum(.015 * np.abs(w - w.mean(1)[:, None]).mean(1), 1e-15)], hs / c * 100, m / c * 100]


def ends(s):
    R = []
    for t, o, h, l, c, V, iu in base(s) or []:
        for i in np.where(iu & (t < E.Y[3]) & (np.arange(len(t)) >= 700) & (np.arange(len(t)) < len(t) - 100))[0]:
            if h[i] >= h[i - 32:i + 33].max() and l[i - 96:i].min() <= h[i] / 1.1 and l[i + 1:i + 97].min() <= h[i] * .9: R.append((-1, *V[i]))
            if l[i] <= l[i - 32:i + 33].min() and h[i - 96:i].max() >= l[i] * 1.1 and h[i + 1:i + 97].max() >= l[i] * 1.1: R.append((1, *V[i]))
    return R


def feat(s):
    import last_peak_study_2026_12_31 as X
    B = json.load(open(BX)); LO, HI, SG = np.array(B["lo"]), np.array(B["hi"]), np.array(B["sg"]); j = E.SY.index(s); kf, rf = X.fund(s); cum = np.r_[0, np.cumsum(rf)] if len(kf) else None; out = []
    for t, o, h, l, c, V, iu in base(s) or []:
        n = len(t); ix = np.where(iu)[0]; ix = ix[(ix >= 700) & (ix < n - 194)]
        if not len(ix): continue
        N = ((V[ix][:, None, :] >= LO) & (V[ix][:, None, :] <= HI)).sum(2)
        for sg in (-1, 1):
            C = np.concatenate([N >= 5, N >= 4], 1) & (np.r_[SG, SG] == sg); w = C.any(1)
            if not w.any(): continue
            k0 = ix[w] + 1; W = k0[:, None] + np.arange(192); en = o[k0]; oo, bad, good = o[W], (l if sg > 0 else h)[W], (h if sg > 0 else l)[W]; cols = [np.full(len(k0), j), np.full(len(k0), sg), t[k0]]
            for sl in SL:
                st = en * (1 - sg * sl); hs = sg * (bad - st[:, None]) <= 0; ks = np.where(hs.any(1), hs.argmax(1), 999)
                for m in TP:
                    tp = en * (1 + sg * sl * m); ht = sg * (good - tp[:, None]) >= 0; kt = np.where(ht.any(1), ht.argmax(1), 999); a = ks <= kt; e = np.minimum(np.minimum(ks, kt), 191); op = oo[np.arange(len(e)), e]; px = np.where(np.minimum(ks, kt) == 999, c[k0 + 191], np.where(a, np.minimum(st, op) if sg > 0 else np.maximum(st, op), tp)); te = t[k0] + (e + 1) * 900
                    fd = cum[np.searchsorted(kf, te // 3600, "right")] - cum[np.searchsorted(kf, t[k0] // 3600 + 1)] if cum is not None else 0.; cols += [te, sg * (px / en - 1) - .002 - sg * fd]
            out.append(np.c_[np.array(cols).T, C[w]])
    if out: np.save(os.path.join(D, s + ".npy"), np.concatenate(out))


def boxes():
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "owner_ranges_study_2026_12_31.py"), encoding="utf-8").read(); src = src[src.index("O = E.O;"):src.index("G = np.load(")]; g = {"E": E, "np": np, "json": json, "urllib": __import__("urllib.request"), "time": __import__("time"), "calendar": __import__("calendar")}; exec(src, g); R = g["R"]; b = {"nm": [], "sg": [], "lo": [], "hi": []}
    def add(nm, sg, lo, hi): b["nm"].append(nm); b["sg"].append(sg); b["lo"].append(list(map(float, lo))); b["hi"].append(list(map(float, hi)))
    for (sg, k), (lo, hi) in R.items():
        for p in PM: add(f"M {MO[k]} ±{p}%", sg, lo - abs(lo) * p / 100, hi + abs(hi) * p / 100)
    with cf.ProcessPoolExecutor(7) as ex: Z = np.array([y for x in ex.map(ends, sorted(set(PS.WIN) | set(E.C60)), chunksize=4) for y in x])
    for sg in (-1, 1):
        z = Z[Z[:, 0] == sg, 1:]
        for p in PW: lo, hi = np.percentile(z, 50 - p / 2, 0), np.percentile(z, 50 + p / 2, 0); add(f"W 가운데 {p}%", sg, lo, hi); print(("LONG", "SHORT")[sg < 0], len(z), f"{p}%", " · ".join(f"{a:.2f}~{c:.2f}" for a, c in zip(lo, hi)))
    json.dump(b, open(BX, "w"))


def ev(a):
    q, sg = a; A = np.load(os.path.join(Q.OUT, "shr_all.npy"), mmap_mode="r"); w = np.where((A[:, 27 + q] > 0) & (A[:, 1] == sg))[0]; A = np.array(A[w][:, :27]); A = A[np.argsort(A[:, 2], kind="stable")]; res = []
    for x in range(12):
        T = np.c_[A[:, :3], A[:, 3 + 2 * x], A[:, 4 + 2 * x]]; fr = {}; k = []
        for i, (s, t, e) in enumerate(zip(T[:, 0].tolist(), T[:, 2].tolist(), T[:, 3].tolist())):
            if t >= fr.get(s, 0): k.append(i); fr[s] = e
        T = T[k]; a_, b_ = T[T[:, 2] < E.Y[3]], T[T[:, 2] >= E.Y[3]]; lo = Q.stat(a_, np.random.default_rng(1))[1] if len(a_) >= 100 else -9; res.append((q, sg, x, len(a_), a_[:, 4].mean() * 100 if len(a_) else 0, lo, len(b_), b_[:, 4].mean() * 100 if len(b_) else 0))
    return res


def run():
    b = json.load(open(BX)); nb = len(b["nm"]); f = [np.load(os.path.join(D, p)) for p in os.listdir(D)]; A = np.concatenate(f); np.save(os.path.join(Q.OUT, "shr_all.npy"), A.astype("f8")); print("자리", len(A), "범위", nb); cells = [(q, b["sg"][q % nb]) for q in range(2 * nb)]
    with cf.ProcessPoolExecutor(6) as ex: R = [y for x in ex.map(ev, cells) for y in x]
    nm = lambda r: f"{b['nm'][r[0] % nb]} · {'5개 모두' if r[0] < nb else '4개 이상'} · {('LONG', 'SHORT')[r[1] < 0]} · 손절 {SL[r[2] // 3]*100:.0f}% 익절 {SL[r[2] // 3]*TP[r[2] % 3]*100:.0f}%"; ok = [r for r in R if r[3] >= 100 and r[6] >= 100]; print("칸", len(R), "· 두 시기 100건 이상", len(ok), "· 21~23 이익", sum(r[4] > 0 for r in ok), "· 둘 다 이익", sum(r[4] > 0 and r[7] > 0 for r in ok), "· 24~26 이익", sum(r[7] > 0 for r in ok))
    for k, t in (("W", "여러 코인"), ("M", "MAGMA")):
        for sg in (-1, 1):
            for n, lab in ((0, "5개 모두"), (1, "4개 이상")): print(f"{t} {('LONG', 'SHORT')[sg < 0]} {lab}:", " | ".join(f"{p} {np.mean([r[4] for r in z]):+.2f}({z[0][3]}) → {np.mean([r[7] for r in z]):+.2f}({z[0][6]})" for p in (PW if k == "W" else PM) for z in [[r for r in R if r[1] == sg and (r[0] >= nb) == n and b["nm"][r[0] % nb].startswith(k) and b["nm"][r[0] % nb].endswith((" " if k == "W" else "±") + f"{p}%")]] if z))
            c = sorted([r for r in R if r[1] == sg and b["nm"][r[0] % nb].startswith(k) and r[5] > -9], key=lambda r: -r[5])
            if c: r = c[0]; print("  1등", nm(r), f"21~23 {r[4]:+.2f}({r[3]} 하한 {r[5]:+.2f})"); Z = A[(A[:, 27 + r[0]] > 0) & (A[:, 1] == sg)]; E.judge("  확인", np.c_[Z[:, :3], Z[:, 3 + 2 * r[2]], Z[:, 4 + 2 * r[2]]], E.bases(1))


if __name__ == "__main__":
    if sys.argv[1] == "feat":
        os.makedirs(D, exist_ok=True); boxes()
        with cf.ProcessPoolExecutor(6) as ex: list(ex.map(feat, sorted(set(PS.WIN) | set(E.C60)), chunksize=2))
    else: run()
