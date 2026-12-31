"""급등·급락 코인의 실제 최고점·최저점에서 지표를 재고, 그 수치로 로직 만들기 (2026-12-31 사장님 「다른 급등과 급락한 심볼코인들도 같은 방식으로 찾아서 로직을 만들어줘」).
사전등록(돌리기 전 고정 · Claude가 정함)
 대상: 급등 = 7일 저가의 2배(pump_swing15m 과 같은 구간) + 급락 = 4시간봉 종가가 7일 고점의 60% 이하, 각각 그 뒤 7일. 24시간 거래대금 1천만 USDT 이상. 15분봉 2021-01~2026-11.
 진짜 끝(재기 전용 · 미래를 봄): 앞뒤 8시간 최고가이고 24시간 전 저가보다 10% 이상 높고 뒤 24시간 안에 10% 이상 내림. 최저점은 정반대.
 로직 ㉮ 상자: 2021~23 진짜 끝에서 잰 밴드 위치·RSI6·RSI12·CCI 의 (끝 쪽에서 센) 하위 25% 값을 넷 다 넘고 8시간 새 끝인 봉 → 4봉 안에 MACD 막대가 처음 꺾이면 다음 시가 진입.
 로직 ㉯ 학습: 1시간마다 한 번, 지표 22개로 순손익을 예측(HistGradientBoosting · 방향·나가기별). 해마다 그 전 자료로만 학습(그 해에 끝나는 거래 제외), 직전 1년 예측의 상위 1% · 3% 값을 넘을 때 진입.
 손절 = 최근 2시간 끝 0.5% 밖(최대 35%). 나가기 E2 = 손절폭 2배(최장 5일) · H = 24시간 뒤. 왕복 0.2% + 실제 펀딩 · 한 종목에 하나 · 계좌 동시 10종목. 칸 = ㉮ 2 + ㉯ 4 = 6.
 판정(2024~26): 평균 > 0 · 같은 방향 아무 때나보다 좋음 · 월 묶음 90% 하한 > 0 · 해마다 이익 · 계좌 수익 > 0 이고 낙폭 40% 이하. 통과해도 새 자료(2026-12) 확인 뒤 가상매매부터.
주문 없음 · 연구 전용. 실행: fetch | feat | box | ml"""
import concurrent.futures as cf, json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import owner_marks_macd_turn_study_2026_12_31 as O
Q, M, PS = O.Q, O.M, O.PS; ema, roll = O.ema, O.roll; D = os.path.join(Q.OUT, "pcx"); C60 = json.load(open(os.path.join(Q.OUT, "crash_60.json"))); IND = ("밴드%", "RSI6", "RSI12", "CCI")
SY = json.load(open(os.environ["PANEL"] + ".json"))["syms"]; Y = [Q.ts(f"{y}-01") for y in range(2021, 2028)]


def fetch():
    need = [(s, m) for s, v in C60.items() for m in PS.months(v)]
    with cf.ThreadPoolExecutor(12) as ex: R = list(ex.map(M.get, need))
    print("파일", len(need), {k: R.count(k) for k in set(R)})


def feat(s):
    import last_peak_study_2026_12_31 as X
    v = PS.WIN.get(s, []) + C60.get(s, []); j = SY.index(s); P = [np.load(p) for m in PS.months(v) if os.path.exists(p := os.path.join(M.C15, f"{s}-{m}.npy"))]
    if not P: return 0
    r = np.concatenate(P); r = r[np.argsort(r[:, 0])]; tt = (r[:, 0] / 1000).astype("i8"); cut = np.r_[0, np.where(np.diff(tt) != 900)[0] + 1, len(tt)]; kf, rf = X.fund(s); cum = np.r_[0, np.cumsum(rf)] if len(kf) else None; ME, GR, BX = [], [], []
    for a, b in zip(cut, cut[1:]):
        if b - a < 1200: continue
        t = tt[a:b]; o, h, l, c, vol = r[a:b, 1:6].T; n = len(t); ip = np.zeros(n, bool); ic = ip.copy()
        for x, y in PS.WIN.get(s, []): ip |= (t >= x) & (t < y)
        for x, y in C60.get(s, []): ic |= (t >= x) & (t < y)
        d = np.diff(c, prepend=c[0]); rs = lambda q: 100 - 100 / (1 + ema(np.maximum(d, 0), 2 * q - 1) / np.maximum(ema(np.maximum(-d, 0), 2 * q - 1), 1e-15)); r6, r12, r24 = rs(6), rs(12), rs(24); m = ema(c, 12) - ema(c, 26); hs = m - ema(m, 9)
        mb, sd = roll(c, 20, np.mean, np.nan), roll(c, 20, np.std, np.nan); pb = 100 * np.nan_to_num((c - mb + 2 * sd) / np.maximum(4 * sd, 1e-15), nan=.5); tp = (h + l + c) / 3; w = O.SW(tp, 9); md = np.abs(w - w.mean(1)[:, None]).mean(1); cc = np.r_[np.zeros(8), (w[:, -1] - w.mean(1)) / np.maximum(.015 * md, 1e-15)]
        mx, mn = lambda x, q: roll(x, q, np.max, np.nan), lambda x, q: roll(x, q, np.min, np.nan); h32, l32, h96, l96 = mx(h, 32), mn(l, 32), mx(h, 96), mn(l, 96); qv = vol * c; q8, q96 = roll(qv, 8, np.mean, np.nan), roll(qv, 96, np.mean, np.nan); ob = np.cumsum(np.sign(d) * qv); lag = lambda x, q: np.r_[np.full(q, np.nan), x[:-q]]
        F = np.c_[pb, r6, r12, r24, cc, hs / c, m / c, (hs - lag(hs, 1)) / c, mx(r6, 14), mn(r6, 14), mx(pb, 14), mn(pb, 14), c / lag(c, 4) - 1, c / lag(c, 16) - 1, c / lag(c, 96) - 1, c / h96 - 1, c / l96 - 1, c / mx(h, 672) - 1, c / mn(l, 672) - 1, q8 / np.maximum(q96, 1e-9), (ob - lag(ob, 96)) / np.maximum(q96 * 96, 1e-9), c / ema(c, 320) - 1]
        I4 = np.c_[pb, r6, r12, cc]; hh, ll = mx(h, 8), mn(l, 8); ix = np.arange(700, n - 482); ix = ix[(ip | ic)[ix]]

        def trade(i, sg, ex):
            en = o[i + 1]; ds = hh[i] * 1.005 / en - 1 if sg < 0 else 1 - ll[i] * .995 / en
            if not .003 < ds <= .35: return None
            st = en * (1 - sg * ds); k0 = i + 1; e = k0 + (480 if ex == 0 else 96); x = np.where(l[k0:e] <= st if sg > 0 else h[k0:e] >= st)[0]; ks = k0 + x[0] if len(x) else e; kt = e
            if ex == 0: g = en * (1 + 2 * sg * ds); x = np.where(h[k0:e] >= g if sg > 0 else l[k0:e] <= g)[0]; kt = k0 + x[0] if len(x) else e
            if ks < e and ks <= kt: k, px = ks, (min(st, o[ks]) if sg > 0 else max(st, o[ks]))
            elif kt < e: k, px = kt, g
            else: k = e - 1; px = c[k]
            fd = cum[np.searchsorted(kf, (t[k] + 899) // 3600, "right")] - cum[np.searchsorted(kf, t[k0] // 3600 + 1)] if cum is not None else 0.
            return t[k0], t[k] + 900, sg * (px / en - 1) - .002 - sg * fd
        for i in ix:
            for sg, z in ((-1, h[i] >= h[i - 32:i + 33].max() and l[i - 96:i].min() <= h[i] / 1.1 and l[i + 1:i + 97].min() <= h[i] * .9), (1, l[i] <= l[i - 32:i + 33].min() and h[i - 96:i].max() >= l[i] * 1.1 and h[i + 1:i + 97].max() >= l[i] * 1.1)):
                new = h[i] >= h32[i] if sg < 0 else l[i] <= l32[i]
                if z or new: ME.append((j, sg, t[i], z, ip[i], *I4[i]))
        for sg in (-1, 1):
            x = -sg * hs; turn = np.r_[False, x[1:] < x[:-1]]; nw = np.where(h >= h32 if sg < 0 else l <= l32)[0]; nw = nw[(nw >= 700) & (nw < n - 490)]; nw = nw[(ip | ic)[nw]]
            for i in nw:
                k = next((k for k in range(i + 1, i + 5) if turn[k]), None)
                if k is not None and (z0 := trade(k, sg, 0)): z1 = trade(k, sg, 1); BX.append((j, sg, *z0, *z1, *I4[i]))
            for i in ix[::4]:
                if (z0 := trade(i, sg, 0)): z1 = trade(i, sg, 1); GR.append((j, sg, *z0, *z1, *F[i], ip[i], ic[i]))
    for nme, x in (("me", ME), ("bx", BX), ("gr", GR)): np.save(os.path.join(D, f"{s}-{nme}.npy"), np.array(x, "f8" if nme != "gr" else "f8"))
    return len(GR)


def allfeat():
    os.makedirs(D, exist_ok=True); L = sorted(set(PS.WIN) | set(C60))
    with cf.ProcessPoolExecutor(7) as ex: R = list(ex.map(feat, L, chunksize=2))
    for k in ("me", "bx", "gr"): x = [np.load(p) for s in L if os.path.exists(p := os.path.join(D, f"{s}-{k}.npy"))]; np.save(os.path.join(Q.OUT, f"pcx_{k}.npy"), z := np.concatenate([y for y in x if len(y)])); print(k, z.shape)
    print("종목", len(L), "1시간 자리", sum(R))


def judge(nm, T, base):
    T = T[np.argsort(T[:, 2], kind="stable")]; fr = {}; keep = []
    for i, x in enumerate(T):
        if x[2] >= fr.get(x[0], 0): keep.append(i); fr[x[0]] = x[3]
    B = T[keep]; b = B[B[:, 2] >= Y[3]]; a = B[B[:, 2] < Y[3]]; rng = np.random.default_rng(1); m, lo, yy = Q.stat(b, rng); ac = Q.acct(b); bs = np.mean([base[int(x)] for x in b[:, 1]]); r = b[:, 4] * 100; ok = [m > 0, m > bs, lo > 0, min(yy) > 0, ac[0] > 0 and ac[1] <= .4]
    print(f"{nm}: 그전 {len(a)}건 {a[:, 4].mean()*100 if len(a) else 0:+.2f}% | 24~26 {len(b)}건 {m:+.2f}%(아무 때나 {bs:+.2f}) 하한 {lo:+.2f} 해마다 {'/'.join(f'{v:+.2f}' for v in yy)} 승률 {(r > 0).mean()*100:.0f}% 이길때 {r[r > 0].mean():+.1f} 질때 {r[r <= 0].mean():+.1f} 상위1%빼면 {np.sort(r)[::-1][max(1, len(r) // 100):].mean():+.2f} | LONG {r[b[:, 1] > 0].mean() if (b[:,1]>0).any() else 0:+.2f}({(b[:, 1] > 0).sum()}) SHORT {r[b[:, 1] < 0].mean() if (b[:,1]<0).any() else 0:+.2f}({(b[:, 1] < 0).sum()}) | 계좌 연 {ac[0]*100:+.0f}% 낙폭 {ac[1]*100:.0f}% {[int(v) for v in ok]}{' 통과' if all(ok) else ''}", flush=True)


def tr(A, ex): return np.c_[A[:, 0], A[:, 1], A[:, 2 + 3 * ex], A[:, 3 + 3 * ex], A[:, 4 + 3 * ex]]
def bases(ex): G = np.load(os.path.join(Q.OUT, "pcx_gr.npy"), mmap_mode="r"); g = tr(G[:, :8], ex); w = g[:, 2] >= Y[3]; return {s: g[w & (g[:, 1] == s), 4].mean() * 100 for s in (-1, 1)}


def box():
    E = np.load(os.path.join(Q.OUT, "pcx_me.npy")); X = np.load(os.path.join(Q.OUT, "pcx_bx.npy")); old = E[:, 2] < Y[3]; cutv = {}
    for sg, nm in ((-1, "최고점"), (1, "최저점")):
        z = (E[:, 1] == sg) & (E[:, 3] > 0)
        for g, w in (("급등 21~23", old & (E[:, 4] > 0)), ("급락 21~23", old & (E[:, 4] == 0)), ("전체 21~23", old), ("전체 24~26", ~old)): print(nm, g, (z & w).sum(), "곳 ·", " · ".join(f"{k} {np.percentile(E[z & w, 5 + i], 50):.0f} ({np.percentile(E[z & w, 5 + i], 25):.0f}~{np.percentile(E[z & w, 5 + i], 75):.0f})" for i, k in enumerate(IND)))
        cutv[sg] = [np.percentile(-sg * E[z & old, 5 + i], 25) for i in range(4)]; inb = (E[:, 1] == sg) & np.all([-sg * E[:, 5 + i] >= cutv[sg][i] for i in range(4)], 0)
        print(f"  상자 {[round(-sg * x) for x in cutv[sg]]} · 상자 안 새 끝 봉 중 진짜 끝: 21~23 {E[inb & old, 3].mean()*100:.1f}%({(inb & old).sum()}) 24~26 {E[inb & ~old, 3].mean()*100:.1f}%({(inb & ~old).sum()}) · 새 끝 봉 전체 {E[(E[:, 1] == sg) & ~old, 3].mean()*100:.1f}%")
    for ex, nm in ((0, "E2 2배"), (1, "H 24시간")): k = np.array([np.all(-x[1] * x[8:12] >= cutv[int(x[1])]) for x in X]); judge("㉮ 상자 " + nm, tr(X[k], ex), bases(ex))


def ml():
    from sklearn.ensemble import HistGradientBoostingRegressor as H
    G = np.load(os.path.join(Q.OUT, "pcx_gr.npy")); ex = int(sys.argv[2]); T = tr(G, ex); F = G[:, 8:].astype("f4"); rng = np.random.default_rng(0); out = {1: [], 3: []}; cor = []
    for y in range(2, 6):
        for sg in (-1, 1):
            s = T[:, 1] == sg; a = np.where(s & (T[:, 3] < Y[y]))[0]; b = np.where(s & (T[:, 2] >= Y[y]) & (T[:, 2] < Y[y + 1]))[0]; f = rng.choice(a, min(len(a), 400000), False); mo = H(max_iter=150, learning_rate=.05, max_leaf_nodes=15, min_samples_leaf=2000, l2_regularization=10, random_state=0, early_stopping=False).fit(F[f], np.clip(T[f, 4], -.3, .5)); p = mo.predict(F[b]); q = mo.predict(F[a[T[a, 2] >= Y[y - 1]]]); cor.append(round(float(np.corrcoef(np.argsort(np.argsort(p)), np.argsort(np.argsort(T[b, 4])))[0, 1]), 3))
            for k in out: out[k].append(T[b[p >= np.quantile(q, 1 - k / 100)]])
    print("예측과 실제 순위 상관(23~26 · SHORT/LONG 번갈아)", cor); bs = bases(ex)
    for k in out: judge(f"㉯ 학습 상위 {k}% " + ("E2 2배", "H 24시간")[ex], np.concatenate(out[k]), bs)


if __name__ == "__main__": {"fetch": fetch, "feat": allfeat, "box": box, "ml": ml}[sys.argv[1]]()
