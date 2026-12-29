"""bundle_one_account(7/7) 을 깨 보는 시험 (2026-12-30). 값은 하나도 바꾸지 않는다.
A 미래 참조: 어느 날 뒤 자료를 모두 지워도 그날까지의 목표 비중이 같은가 · B 우연 범위(20일 묶음) · C 상위 3·10 종목 빼기 · D 로직 하나씩 빼기 · E 체결 0.30%
F 안 쓴 자료: 2026-12-01 ~ 어제(어느 묶음 시험에도 안 쓴 달 — BRK·T·M·X 는 12-26 까지 따로 본 적 있음). 실행 전 고정 · 한 달이라 판정이 아니라 참고.
실행: OUTDIR=<폴더> py -3.14 bundle_attack_2026_12_30.py"""
import concurrent.futures as cf, glob, json, os, sys, time, urllib.request
import numpy as np
import bundle_one_account_study_2026_12_30 as Z
M, K, X, N0 = Z.M, Z.K, Z.X, Z.N
OUT = os.environ["OUTDIR"]; T2, F2 = os.path.join(OUT, "tail2"), os.path.join(OUT, "fund2")
KS = ("old", "C1", "G1", "G2", "G3")


def get(u):
    for k in range(4):
        try:
            return json.load(urllib.request.urlopen(u, timeout=20))
        except Exception:  # noqa: BLE001
            time.sleep(2 + 3 * k)
    return None


def fetch(s):
    a, b = os.path.join(T2, s + ".json"), os.path.join(F2, s + ".json")
    if not os.path.exists(a):
        r = get(f"https://fapi.binance.com/fapi/v1/klines?symbol={s}&interval=1d&startTime=1792281600000&limit=99")
        if r is None: return "kfail"
        json.dump([x for x in r if int(x[6]) < time.time() * 1000], open(a, "w"))
    if not os.path.exists(b):
        old = json.load(open(os.path.join(M.FULL, s + ".json"))) if os.path.exists(os.path.join(M.FULL, s + ".json")) else []
        t = max(1796083200000, (old[-1][0] if old else 0) + 1); new = []
        while True:
            r = get(f"https://fapi.binance.com/fapi/v1/fundingRate?symbol={s}&startTime={t}&limit=1000"); time.sleep(0.6 * 2)
            if r is None: return "ffail"
            new += [[int(x["fundingTime"]), float(x["fundingRate"])] for x in r]
            if len(r) < 1000: break
            t = int(r[-1]["fundingTime"]) + 1
        json.dump(old + new, open(b, "w"))
    return "ok"


def jobx(a):
    k, end, cut, fresh = a
    M.A1 = end; Z.N = K.N = end - M.A0
    if fresh:
        X.TAIL = T2; M.FULL = F2
    if cut:
        f0 = X.panel
        def p2(t):
            r = list(f0(t)); c = cut - r[1]
            for x in r[2:]: x[c:] = np.nan
            return tuple(r)
        X.panel = p2; g0 = M.funding
        def g2(*x):
            r = [v.copy() for v in g0(*x)]; c = cut - x[1] // 24
            for v in r: v[c:] = 0
            return tuple(r)
        M.funding = g2; l0 = M.last_bar; M.last_bar = lambda C: np.full(C.shape[1], len(C) + 9)      # 폐지일은 그날까지 모른다고 두면 달라질 수 있어 아래에서 같은 방식끼리 비교
    return Z.job(k)


def build(ex, end, cut=None, fresh=False):
    R, H, D, ref = {}, {}, None, None
    for syms, o, d in ex.map(jobx, [(k, end, cut, fresh) for k in KS]):
        ref = ref or syms; D = d or D
        for n, (r, h) in o.items(): R[n], H[n] = r, np.nan_to_num(h)
    Z.N = K.N = end - M.A0
    return R, H, D, ref


if __name__ == "__main__":
    os.makedirs(T2, exist_ok=True); os.makedirs(F2, exist_ok=True)
    if "fetch" in sys.argv:
        q = np.load(os.path.join(OUT, "bundle_T.npz"), allow_pickle=True); live = {s["symbol"] for s in get("https://fapi.binance.com/fapi/v1/exchangeInfo")["symbols"]}
        todo = [s for s in q["syms"] if s in live]; t0 = time.time()
        with cf.ThreadPoolExecutor(4) as ex: r = list(ex.map(fetch, todo))
        print(len(todo), {k: r.count(k) for k in set(r)}, round(time.time() - t0)); sys.exit()
    st = lambda E: M.stats(E, M.A0, 24); f = lambda T, D, s, c=.001, d=0: Z.account(T, D, s, 3000.0, c, d)[0]
    with cf.ProcessPoolExecutor(5) as ex:
        R, H, D, S = build(ex, Z.M.A0 + N0); T, _ = Z.target(R, H); E = f(T, D, S); r = E[1:] / E[:-1] - 1; b = st(E); print("기본", b)
        d = (np.arange(len(r)) + M.A0).astype("datetime64[D]"); mo = d.astype("datetime64[M]"); ms = np.array([np.prod(1 + r[mo == x]) - 1 for x in np.unique(mo)])[6:]
        w = E / np.maximum.accumulate(E); under = mx = 0
        for v in w[180:]: under = under + 1 if v < 1 else 0; mx = max(mx, under)
        print("최악 하루", round(r.min(), 4), "최악 달", round(ms.min(), 3), "가장 긴 회복(일)", mx, "1년 보유 손실 비율", round(float(np.mean(E[180 + 365:] < E[180:-365])), 3))
        g = np.random.default_rng(7)
        for lab, x in (("전체", r[180:]), ("2024~", r[M.A2 - M.A0:])):
            m = [np.concatenate([x[s:s + 20] for s in g.integers(0, len(x) - 20, len(x) // 20 + 1)])[:len(x)].mean() * 365 for _ in range(3000)]; print("B 연 90% 범위", lab, np.round(np.percentile(m, [5, 95]), 3))
        O = D["O"]; ret = np.zeros(O.shape); ret[:-1] = np.nan_to_num(O[1:] / O[:-1] - 1); by = (T * ret).sum(0); o = np.argsort(-by)
        for k in (3, 10):
            T3 = T.copy(); T3[:, o[:k]] = 0; x = st(f(T3, D, S)); print("C 상위", k, "뺌", [S[j] for j in o[:min(k, 3)]], x["cagr"], x["sharpe"], x["sh24"], x["dd"])
        x = st(f(T, D, S, .003)); print("E 체결 0.30%", x["cagr"], x["sharpe"], x["sh24"], x["dd"])
        for n in Z.NAMES:
            nm = Z.NAMES; Z.NAMES = tuple(q for q in nm if q != n); R2 = {q: R[q] for q in Z.NAMES}; T4, _ = Z.target(R2, H); Z.NAMES = nm; x = st(f(T4, D, S)); print("D 뺌", n, x["cagr"], x["sharpe"], x["sh24"], x["dd"])
        for c in ("2023-06-15", "2026-03-10"):
            c = M.day(c); q = c - M.A0; R1, H1, _, _ = build(ex, M.A0 + N0, c); T1, _ = Z.target(R1, H1); print("A 자름", np.datetime64(c, "D"), "그날까지 비중 최대 차이", round(float(np.abs(T1[:q] - T[:q]).max()), 6), "다른 날 수", int((np.abs(T1[:q] - T[:q]).max(1) > 1e-6).sum()))
