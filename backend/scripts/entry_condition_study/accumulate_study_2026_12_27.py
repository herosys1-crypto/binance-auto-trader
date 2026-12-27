"""적게 시작해 매달 적립 (2026-12-27 사장님 「아니면 꾸준하게 적게 시작해서 적립해서 할수 있는 방법도」). 매월 1일 100 USDT, 비용 한쪽 0.10%, 현물(펀딩·청산 없음). 주문·키 없음.
비교(미리 고정): BTC 적립 · BTC+ETH 반반 · BTC 추세 적립(전날 종가가 200일 평균 위일 때만 보유, 아래면 현금으로 모아 둠) · 거래대금 상위 10 알트 적립(매월 균등, 상폐 포함) · 일봉 8개 묶음 · BTC 추세 절반 + 묶음 절반(매월 맞춤)."""
import concurrent.futures as cf, json, os, sys, urllib.request, warnings
import numpy as np
warnings.filterwarnings("ignore"); np.seterr(all="ignore"); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import combo_cost_study_2026_12_27 as K
M = K.M; E0 = M.day("2017-08-17")


def spot(s):
    o, t = {}, 1502928000000
    while True:
        r = json.load(urllib.request.urlopen(f"https://data-api.binance.vision/api/v3/klines?symbol={s}&interval=1d&startTime={t}&limit=1000", timeout=30))
        for b in r:
            o[int(b[0]) // 86_400_000] = float(b[4])
        if len(r) < 1000:
            return o
        t = int(r[-1][0]) + 86_400_000


def run(ret, d0, a, z):
    """ret[d] = d일 수익률(d0 부터). 매월 1일 시작에 100 넣고 그날 수익부터 받음 → (넣은 돈, 끝 값, 넣은 돈 대비 최저, 단위가격 최대낙폭, 연 환산 IRR)."""
    v = p = 0.0; u = pk = 1.0; dd = 0; low = 9; fl = []; hist = []
    for d in range(a, z):
        if str(np.datetime64(d, "D")).endswith("-01"):
            v += 100 * 0.999; p += 100; fl.append(d)
        r = ret[d - d0]; v *= 1 + r; u *= 1 + r; pk = max(pk, u); dd = max(dd, 1 - u / pk)
        if p >= 600:
            low = min(low, v / p)
    lo, hi = -0.95, 5.0
    for _ in range(80):
        m = (lo + hi) / 2; lo, hi = (m, hi) if sum(100 * (1 + m) ** ((z - f) / 365) for f in fl) < v else (lo, m)
    return p, v, low, dd, lo


if __name__ == "__main__":
    with cf.ProcessPoolExecutor(2) as ex:
        f = [ex.submit(K.job, (k, 0.001, 0)) for k in ("old", "new")]; b, e = spot("BTCUSDT"), spot("ETHUSDT"); R = {}
        for x in f:
            R.update(x.result()[1])
    z = M.A1; n = z - E0; px = lambda o: np.array([o.get(E0 + i, np.nan) for i in range(n)]); B, E = px(b), px(e)
    dr = lambda P: np.nan_to_num(np.append(0, P[1:] / P[:-1] - 1)); rb, re_ = dr(B), dr(E); be = (rb + re_) / 2
    ma = np.array([np.nan if i < 200 else B[i - 200:i].mean() for i in range(n)]); on = np.append(False, B[:-1] > ma[1:]); tr = on * rb - np.abs(np.diff(on.astype(float), prepend=0)) * 0.001
    bun = K.combo(R); off = M.A0 - E0; X = {"BTC 적립": rb, "BTC+ETH 반반": be, "BTC 추세 적립": tr}
    P = M.daily(); C, q, sy, t0 = P["C"], P["x"]["q30"], P["syms"], P["t0"]; alt = np.zeros(n); W = None; ban = np.array([s in ("BTCUSDT", "ETHUSDT") or s in M.STAB for s in sy])
    for d in range(M.A0, z):
        i = d - t0
        if W is None or str(np.datetime64(d, "D")).endswith("-01"):
            o = np.argsort(-np.where(ban | ~np.isfinite(C[i - 1]), -1, q[i - 1]))[:10]; N = np.zeros(len(sy)); N[o] = .1; c = np.abs(N - (W if W is not None else 0)).sum() * 0.001; W = N
        else:
            c = 0
        g = np.nan_to_num(C[i] / C[i - 1] - 1); alt[d - E0] = W @ g - c; W = W * (1 + g); W = W / W.sum()
    pad = lambda r: np.concatenate([np.zeros(off), r[:n - off]]); Y = dict(X); Y["알트 상위10 적립"] = alt; Y["8개 묶음 적립"] = pad(bun); Y["BTC추세+묶음 반반"] = (tr + pad(bun)) / 2
    print("== 2021-01 부터 매월 100 (71개월)")
    for k, r in Y.items():
        p, v, low, dd, irr = run(r, E0, M.A0, z); yr = (np.arange(M.A0, z)).astype("datetime64[D]").astype("datetime64[Y]"); s = r[off:]
        print(f"{k:16s} 넣은 돈 {p:,.0f} → {v:,.0f} ({v/p-1:+.0%}) · 연 {irr:+.1%} · 넣은 돈 대비 최저 {low-1:+.0%} · 최대낙폭 {dd:.0%} · 해별", {str(y): f"{np.prod(1+s[yr==y])-1:+.0%}" for y in np.unique(yr)})
    ms = lambda a: [d for d in range(a, z) if str(np.datetime64(d, "D")).endswith("-01")]
    for tag, a, D in (("2018-03 부터 아무 달에 시작", M.day("2018-03-06"), X), ("2021-01 부터 아무 달에 시작", M.A0, Y)):
        for L in (1, 3):
            print(f"== {tag} · {L}년 적립")
            for k, r in D.items():
                o = np.array([(lambda t: t[1] / t[0] - 1)(run(r, E0, s, s + 365 * L)) for s in ms(a) if s + 365 * L <= z]); print(f"{k:16s} 시작달 {len(o)} · 이익으로 끝남 {np.mean(o > 0):.0%} · 보통 {np.median(o):+.0%} · 최악 {o.min():+.0%} · 최고 {o.max():+.0%}")
