"""4시간봉으로 자리를 정하고 15분봉·보조지표로 최고점·최저점을 잡아 들어가기 (2026-12-31 사장님 「4시간을 기본으로 하고 15분차트와 보조지표에서 최고점과 최저점을 활용해줘」).

사전등록(돌리기 전 고정 · Claude가 정함). 684종목(상장폐지 포함) · 15분봉은 data.binance.vision 월별 파일.
 자리(4시간봉 마감): SHORT = 7일 최고가이면서 24시간에 20% 넘게 오름 · LONG = 7일 최저가이면서 24시간에 20% 넘게 내림 · 24시간 거래대금 1천만 USDT 이상 · 종목마다 7일에 한 번.
   방향·기간(2021~23 / 2024~26-11)마다 무작위 최대 800건.
 진입: 자리 뒤 48시간 안 15분봉에서 첫 신호 → 다음 봉 시가. (LONG 은 위아래를 뒤집어 같은 규칙)
   A 고점 뒤 3시간 안에 EMA20 아래 마감 · B RSI14·MACD 약세 다이버전스(8~64봉 앞 고점보다 가격은 높고 RSI 5 이상·MACD 막대 낮음) 뒤 첫 꺾임
   C 볼린저(20,2) 위 + RSI 75 이상 고점 뒤 밴드 안으로 꺾임 · D 거래량 3배 고점 뒤 그 봉 가운데 아래 마감 · E 2시간 안에 A~D 중 둘 이상
   비교: Z = 4시간봉 꺾임(지금 방식) 진입 · R = 같은 48시간 안 아무 때나(무작위)
 손절 = 그때까지의 고점 0.5% 위(거리 1~12%, 넘으면 안 들어감). 청산: 1·2·3배 익절 / 익절 없이 48시간. 같은 봉이면 손절 먼저 · 비용 0.14% · 실제 펀딩.
 고르기 2021~23 평균 1등(방향마다, A~E × 4 = 20칸) → 확인 2024~26.
 쓸 만함 = 확인 평균 > 0 · 월 묶음 90% 하한 > 0 · 해마다 이익 · 좋은 3개월 빼도 이익 · 같은 청산의 R 보다 좋음.
주문 없음 · 연구 전용. 실행: events | fetch | run  (PANEL OUTDIR)"""
import concurrent.futures as cf, datetime as dt, io, json, os, sys, urllib.request, zipfile
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
OUT = os.environ["OUTDIR"]; EV = os.path.join(OUT, "mtf_ev.json"); C15 = os.path.join(OUT, "c15"); S1 = 1704067200
mon = lambda s: dt.datetime.fromtimestamp(s, dt.timezone.utc).strftime("%Y-%m")


def events():
    import last_peak_study_2026_12_31 as X
    J = X.J; t0 = J["t0"] * 3600; E = []
    for j, s in enumerate(J["syms"]):
        o, h, l, c, q, ok = X.bars4(j, t0); last = {1: -99, -1: -99}; q = np.nan_to_num(q)
        for k in range(44, len(c)):
            if not ok[k - 42:k + 1].all() or q[k - 5:k + 1].sum() < 1e7: continue
            t = t0 + (k + 1) * 14400
            if not 1609459200 <= t < 1796083200 - 5 * 86400: continue
            up = h[k] >= h[k - 42:k + 1].max() and h[k] >= 1.2 * l[k - 6:k + 1].min(); dn = l[k] <= l[k - 42:k + 1].min() and l[k] <= .8 * h[k - 6:k + 1].max()
            for sd, y in ((-1, up), (1, dn)):
                if y and k - last[sd] >= 42: last[sd] = k; E.append((s, sd, t))
    rng = np.random.default_rng(7); R = []
    for sd in (-1, 1):
        for a in (0, 1):
            w = [e for e in E if e[1] == sd and (e[2] >= S1) == bool(a)]; ix = rng.permutation(len(w))[:800]; R += [w[i] for i in ix]; print(sd, a, len(w), "→", len(ix))
    json.dump(R, open(EV, "w")); print("파일", len({(e[0], m) for e in R for m in (mon(e[2] - 3 * 86400), mon(e[2] + 4 * 86400 + 7200))}))


def get(a):
    s, m = a; p = os.path.join(C15, f"{s}-{m}.npy")
    if os.path.exists(p): return 0
    for _ in range(3):
        try:
            z = zipfile.ZipFile(io.BytesIO(urllib.request.urlopen(f"https://data.binance.vision/data/futures/um/monthly/klines/{s}/15m/{s}-15m-{m}.zip", timeout=30).read())); L = z.read(z.namelist()[0]).decode().splitlines()
            r = np.array([[float(x) for x in b.split(",")[:6]] for b in L if b[:1].isdigit()]); np.save(p, r); return 1
        except urllib.error.HTTPError as e:
            if e.code == 404: return -1
        except Exception: pass
    return -2


def fetch():
    os.makedirs(C15, exist_ok=True); need = sorted({(e[0], m) for e in json.load(open(EV)) for m in (mon(e[2] - 3 * 86400), mon(e[2] + 4 * 86400 + 7200))})
    with cf.ThreadPoolExecutor(12) as ex: R = list(ex.map(get, need))
    print("필요", len(need), {k: R.count(k) for k in set(R)})


def ema(x, n):
    y = np.empty_like(x); a = 2 / (n + 1); y[0] = x[0]
    for i in range(1, len(x)): y[i] = y[i - 1] + a * (x[i] - y[i - 1])
    return y


def job(e):
    import last_peak_study_2026_12_31 as X
    s, sd, t = e; P = [os.path.join(C15, f"{s}-{m}.npy") for m in sorted({mon(t - 3 * 86400), mon(t + 4 * 86400 + 7200)})]; P = [p for p in P if os.path.exists(p)]
    if not P: return []
    r = np.concatenate([np.load(p) for p in P]); tt = r[:, 0] / 1000; i0 = int(np.searchsorted(tt, t)); a = max(0, i0 - 280); r = r[a:i0 + 192 + 200]; tt = tt[a:i0 + 392]; i0 -= a
    if i0 < 100 or len(r) < i0 + 300 or tt[i0] != t or np.any(np.diff(tt) != 900): return []
    o, h, l, c, v = r[:, 1:].T; O, H, L, C = o, h, l, c
    if sd > 0: o, c, h, l = 1 / O, 1 / C, 1 / L, 1 / H                      # LONG = 뒤집은 차트의 SHORT
    n = len(c); e20 = ema(c, 20); d = np.diff(c, prepend=c[0]); g, b = ema(np.maximum(d, 0), 27), ema(np.maximum(-d, 0), 27); rsi = 100 - 100 / (1 + g / np.maximum(b, 1e-15)); mc = (ema(c, 12) - ema(c, 26)); hist = mc - ema(mc, 9)
    W = np.lib.stride_tricks.sliding_window_view(c, 20); m20 = np.r_[np.full(19, np.nan), W.mean(1)]; up = m20 + 2 * np.r_[np.full(19, np.nan), W.std(1)]; va = np.r_[np.full(20, np.nan), np.lib.stride_tricks.sliding_window_view(v, 20).mean(1)[:-1]]
    kf, rf = X.fund(s); fire = {}; hits = {}; pk = i0 - 16 + int(np.argmax(h[i0 - 16:i0]))
    for i in range(i0, i0 + 192):
        if h[i] > h[pk]: pk = i
        red = c[i] < c[i - 1] and c[i] < o[i]; now = []
        if c[i] < e20[i] and c[i - 1] >= e20[i - 1] and i - pk <= 12: now.append("A")
        if red and 0 < i - pk <= 8 and pk >= 64:
            q = pk - 64 + int(np.argmax(h[pk - 64:pk - 7]))
            if h[pk] > h[q] and rsi[pk] < rsi[q] - 5 and hist[pk] < hist[q]: now.append("B")
            if h[pk] > up[pk] and rsi[pk] >= 75 and c[i] < up[i] and c[i] < l[pk]: now.append("C")
        if 0 <= i - pk <= 4 and v[pk] >= 3 * va[pk] and c[i] < (h[pk] + l[pk]) / 2: now.append("D")
        for z in now: hits[z] = i; fire.setdefault(z, (i, h[pk]))
        if now and sum(i - k <= 8 for k in hits.values()) >= 2: fire.setdefault("E", (i, h[pk]))
        if (tt[i] + 900) % 14400 == 0 and i - 31 >= 0 and c[i] < o[i - 15] and c[i] < c[i - 16]: fire.setdefault("Z", (i, h[pk]))
    i = i0 + int(np.random.default_rng(int(t) % 99991 + len(s)).integers(0, 192)); fire["R"] = (i, h[i0 - 16:i + 1].max()); R = []
    for z, (i, top) in fire.items():
        en, st = o[i + 1], top * 1.005; ds = st / en - 1
        if ds > .12: continue
        st = max(st, en * 1.01); ds = st / en - 1
        for tp in (1, 2, 3, 0):
            x = None; m = i + 192
            for k in range(i + 1, m + 1):
                if h[k] >= st: x = max(st, o[k]); break
                if tp and l[k] <= en * (1 - tp * ds): x = min(en * (1 - tp * ds), o[k]) if k > i + 1 else en * (1 - tp * ds); break
            if x is None: k = m; x = c[k]
            ret = (en / x - 1) if sd > 0 else (1 - x / en)                 # 뒤집은 차트면 실제 가격 = 1/x
            fd = rf[slice(*np.searchsorted(kf, [tt[i + 1] // 3600 + 1, tt[k] // 3600 + 1]))].sum() if len(kf) else 0.
            R.append((z, sd, tp, int(t), ret - .0014 - sd * fd, ds, int(tt[i + 1]), int(tt[k]) + 900))
    return R


def run():
    E = json.load(open(EV)); R = []
    with cf.ProcessPoolExecutor(6) as ex:
        for x in ex.map(job, E, chunksize=40): R += x
    json.dump(R, open(os.path.join(OUT, "mtf_r.json"), "w")); rng = np.random.default_rng(1)

    def st(w):
        y, r = np.array([x[3] for x in w]), np.array([x[4] for x in w]); u, z = np.unique(y // 2629800, return_inverse=True); A, B = np.bincount(z, r), np.bincount(z); ix = rng.integers(0, len(u), (3000, len(u))); lo = np.quantile(A[ix].sum(1) / B[ix].sum(1), .05); kp = ~np.isin(z, np.argsort(-A)[:3])
        return r.mean(), lo, [r[(y >= a) & (y < b)].mean() for a, b in ((S1, 1735689600), (1735689600, 1767225600), (1767225600, 9e9))], r[kp].mean(), (r > 0).mean(), len(r)
    for sd in (-1, 1):
        T = []; base = {}
        for z in "ABCDEZR":
            for tp in (1, 2, 3, 0):
                w = [x for x in R if x[0] == z and x[1] == sd and x[2] == tp]; s = [x[4] for x in w if x[3] < S1]; f = [x for x in w if x[3] >= S1]
                if len(s) < 40 or len(f) < 40: continue
                k = st(f)
                if z in "ZR": base[z, tp] = k; print(f"  비교 {'4H 꺾임' if z == 'Z' else '무작위'} 익절{tp}: 고르기 {len(s)} {np.mean(s)*100:+.2f}% → {k[5]}건 승률 {k[4]*100:.0f}% {k[0]*100:+.2f}%")
                else: T.append((np.mean(s), len(s), z, tp, k, np.median([x[5] for x in f])))
        T.sort(key=lambda x: -x[0]); print(f"== {'LONG' if sd > 0 else 'SHORT'} 칸 {len(T)} · 고르기 이익 {sum(x[0]>0 for x in T)} · 확인 이익 {sum(x[4][0]>0 for x in T)}")
        for q, (g, ns, z, tp, k, ds) in enumerate(T):
            ok = k[0] > 0 and k[1] > 0 and min(k[2]) > 0 and k[3] > 0 and k[0] > base.get(("R", tp), (9,))[0]
            if q < 6 or ok: print(f" {'★' if q == 0 else ' '}{z} 익절{tp}: 고르기 {ns}건 {g*100:+.2f}% → {k[5]}건 승률 {k[4]*100:.0f}% {k[0]*100:+.2f}%(하한 {k[1]*100:+.2f}) 해마다 {'/'.join(f'{v*100:+.2f}' for v in k[2])} 3개월빼면 {k[3]*100:+.2f} 손절폭 {ds*100:.1f}%{' 통과' if ok else ''}")


if __name__ == "__main__": {"events": events, "fetch": fetch, "run": run}[sys.argv[1]]()
