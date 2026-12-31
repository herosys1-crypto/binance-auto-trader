"""거래량 터진 저점 LONG 반박 (2026-12-31) — 확인 시험 통과 뒤. 익절 2배 고정.
 port: 앞 표본+안 쓴 자리 전부를 시간순으로, 실제 진입·청산 시각으로 동시 보유 1·3·5·10 · 건당 같은 금액 · 추가 비용 0/0.2%. 날짜 묶음(같은 날 한 표)으로도 평균.
 dec : 2026-12-01~31 새 자료(바이낸스 공개 시세, 지금 거래 중인 종목). 주문 없음 · 연구 전용."""
import concurrent.futures as cf, json, os, sys, time, urllib.request
import numpy as np
import mtf_4h_15m_study_2026_12_31 as M
EV2 = os.path.join(M.OUT, "mtf_ev2.json"); SL = 900


def one(e):
    """M.job 의 D·익절2 에 진입·청산 시각을 붙인다(같은 규칙으로 끝난 시각만 다시 찾음)."""
    return [(x[6], x[4], x[7], e[0]) for x in M.job(e) if x[0] == "D" and x[2] == 2]


def port():
    E = [e for e in json.load(open(M.EV)) if e[1] == 1] + json.load(open(EV2)); R = []
    with cf.ProcessPoolExecutor(6) as ex:
        for x in ex.map(one, E, chunksize=60): R += x
    R.sort(); t = np.array([x[0] for x in R]); r = np.array([x[1] for x in R]); xt = np.array([x[2] for x in R]); json.dump(R, open(os.path.join(M.OUT, "vb.json"), "w"))
    d = t // 86400; u, z = np.unique(d, return_inverse=True); g = np.bincount(z, r) / np.bincount(z); y = u * 86400
    print(f"전부 {len(r)}건 {r.mean()*100:+.2f}% · 날짜 {len(u)}일, 같은 날을 한 표로 {g.mean()*100:+.2f}% · 가장 몰린 날 {np.sort(np.bincount(z))[-5:]}건"); yy = lambda v, s: {k: round(v[(s >= a) & (s < a + 31557600)].mean() * 100, 2).item() for k, a in zip(range(2021, 2027), range(1609459200, 1609459200 + 6 * 31557600, 31557600))}
    print("  날짜 묶음 해마다", yy(g, y))
    for n in (1, 3, 5, 10):
        rng = np.random.default_rng(3); T = []
        for _ in range(200):
            act = []; p = []; q = []
            for i in np.lexsort((rng.random(len(t)), t)):                   # 같은 시각이면 무작위 순서
                act = [a for a in act if a > t[i]]
                if len(act) < n: act.append(xt[i]); p.append(r[i]); q.append(t[i])
            p, q = np.array(p), np.array(q); c = np.cumsum(p - .001) / n; T.append((len(p), p.mean(), c[-1] / 5.92, (np.maximum.accumulate(np.r_[0, c]) - np.r_[0, c]).max(), *yy(p, q).values()))
        m = np.median(T, 0); print(f"  동시 {n}: {m[0]:.0f}건 건당 {m[1]*100:+.2f}%(추가비용 0.1% 전) · 뺀 뒤 계좌 연 {m[2]*100:+.1f}% 낙폭 {m[3]*100:.0f}% · 연 수익이 0 아래인 순서 {np.mean([x[2] < 0 for x in T])*100:.0f}% · 해마다 {[round(v, 2) for v in m[4:]]}")


def dec():
    def get(p, w=.12):
        time.sleep(w); return json.load(urllib.request.urlopen("https://fapi.binance.com" + p, timeout=20))
    t0 = 1796083200 - 12 * 86400; now = time.time()
    syms = [s["symbol"] for s in get("/fapi/v1/exchangeInfo")["symbols"] if s["status"] == "TRADING" and s["contractType"] == "PERPETUAL" and s["quoteAsset"] == "USDT" and s.get("underlyingType", "COIN") == "COIN"]
    def k4(s):
        try: return s, np.array([[float(b[i]) for i in (0, 2, 3, 7)] for b in get(f"/fapi/v1/klines?symbol={s}&interval=4h&startTime={t0*1000}&limit=300") if b[6] < now * 1000])
        except Exception: return s, None
    with cf.ThreadPoolExecutor(2) as ex: K = dict(ex.map(k4, syms))
    E = []
    for s, a in K.items():
        if a is None or len(a) < 50: continue
        last = -99
        for k in range(42, len(a)):
            t = int(a[k, 0] / 1000) + 14400
            if a[k - 5:k + 1, 3].sum() < 1e7 or t < 1796083200 or t > now - 3 * 86400: continue
            if a[k, 2] <= a[k - 42:k + 1, 2].min() and a[k, 2] <= .8 * a[k - 6:k + 1, 1].max() and k - last >= 42: last = k; E.append((s, 1, t))
    M.C15 = os.path.join(M.OUT, "c15dec"); os.makedirs(M.C15, exist_ok=True); import last_peak_study_2026_12_31 as X
    F = {}
    def fund(s):
        if s in F: return F[s]
        v = get(f"/fapi/v1/fundingRate?symbol={s}&startTime={t0*1000}&limit=1000", .3); F[s] = np.array([x["fundingTime"] // 3600000 for x in v]), np.array([float(x["fundingRate"]) for x in v]); return F[s]
    X.fund = fund; M.mon = lambda s: "2026-12"; R = []
    for s in {e[0] for e in E}:
        if os.path.exists(os.path.join(M.C15, f"{s}-2026-12.npy")): continue
        z = []; a = t0 * 1000
        while a < now * 1000:
            b = get(f"/fapi/v1/klines?symbol={s}&interval=15m&startTime={a}&limit=1500", .45); z += [[float(x) for x in q[:6]] for q in b if q[6] < now * 1000]; a = b[-1][0] + 900000 if len(b) == 1500 else now * 1000
        z = np.array(z); pad = np.repeat(z[-1:], 400, 0); pad[:, 0] = z[-1, 0] + 900000 * np.arange(1, 401); pad[:, 1:5] = z[-1, 4]; np.save(os.path.join(M.C15, f"{s}-2026-12.npy"), np.r_[z, pad])      # 아직 안 끝난 것은 지금 가격으로
    for e in E: R += [(e[0], x[0], x[2], x[4]) for x in M.job(e) if x[0] in "DR"]
    print("12월 자리", len(E))
    for z in "DR":
        for tp in (2, 3, 0): r = np.array([x[3] for x in R if x[1] == z and x[2] == tp]); print(f"  {'거래량 저점' if z == 'D' else '무작위'} 익절{tp}: {len(r)}건 승률 {(r>0).mean()*100:.0f}% {r.mean()*100:+.2f}%")
    print("  ", " ".join(f"{x[0][:-4]}{x[3]*100:+.0f}" for x in sorted((x for x in R if x[1] == "D" and x[2] == 2), key=lambda x: -x[3])))


if __name__ == "__main__": {"port": port, "dec": dec}[sys.argv[1]]()
