"""「폭락 뒤 저점에서 크게 튄 자리 SHORT」 깨 보기 (2027-01-01, wait_and_strike 의 R 칸에서 뒤늦게 보임 → 채택 전 공격).

사전등록(돌리기 전 고정 · Claude가 정함). 뒤늦게 고른 칸이므로 통과해도 가상매매 후보까지만.
 후보 = 7일 3배 이상 폭등 → 고점 −40% → 그때까지 최저가 +50% 지정가 SHORT(고점의 80% 아래, 4시간봉마다 새로) · 손절 35 익절 40 · 72시간.
 공격 ① 2024~26 에서 앞 시험의 다섯 기준(평균·날짜 묶음 90% 하한·5일 빼기·5종목 빼기 > 0, 계좌 낙폭 40% 이하)
      ② 이웃 48칸(배수 2.5·3·4 × 튄 폭 40·60·70·90 × 나가기 4) 가운데 80% 이상이 2024~26 평균 > 0
      ③ 안 쓴 자료 2026-12-01~12-31(지금 상장 종목) 평균 > 0, MAGMA 를 빼도 > 0
 셋 다 넘어야 후보. 주문 없음."""
import os, json, sys, time, urllib.request, urllib.parse
import numpy as np
import wait_and_strike_study_2027_01_01 as W
from concurrent.futures import ProcessPoolExecutor
MODE = os.environ.get("MODE", "near"); W.GS = (2.5, 3, 4); W.XS = dict(T=(), F=(), R=(.4, .5, .6, .7, .8, .9)); OUT = os.environ["OUTDIR"]


def get(u):
    for n in range(4):
        try:
            with urllib.request.urlopen("https://fapi.binance.com" + urllib.parse.quote(u, safe="/?&="), timeout=20) as r:
                if int(r.headers.get("x-mbx-used-weight-1m", 0)) > 1200: time.sleep(20)
                return json.load(r)
        except Exception:
            if n == 3: raise
            time.sleep(5)


def fetch():
    syms = [s["symbol"] for s in get("/fapi/v1/exchangeInfo")["symbols"] if s["contractType"] == "PERPETUAL" and s["quoteAsset"] == "USDT" and s["status"] == "TRADING"]
    from concurrent.futures import ThreadPoolExecutor as TP
    def day(s):
        k = get(f"/fapi/v1/klines?symbol={s}&interval=1d&limit=50"); h = [float(b[2]) for b in k]; l = [float(b[3]) for b in k]
        return s, max((h[i] / min(l[max(0, i - 7):i + 1]) for i in range(len(k))), default=0)
    with TP(4) as ex: big = [s for s, g in ex.map(day, syms) if g >= 2.4]
    t0 = 1794268800; n = (int(time.time()) - t0) // 3600; A = np.full((n, len(big), 5), np.nan, "f4"); FD = {}         # 2026-11-10 00:00 UTC
    for j, s in enumerate(big):
        for b in get(f"/fapi/v1/klines?symbol={s}&interval=1h&startTime={t0*1000}&limit=1500"):
            i = b[0] // 3600000 - t0 // 3600
            if 0 <= i < n: A[i, j] = [float(b[x]) for x in (1, 2, 3, 4, 7)]
        FD[s] = [(x["fundingTime"] // 3600000, float(x["fundingRate"])) for x in get(f"/fapi/v1/fundingRate?symbol={s}&startTime={t0*1000}&limit=1000")]
    np.save(OUT + "/dec1h.npy", A); json.dump(dict(t0=t0 // 3600, syms=big), open(OUT + "/dec1h.npy.json", "w")); json.dump(FD, open(OUT + "/dec1h_fund.json", "w")); print("종목", len(syms), "크게 움직인", len(big))


if MODE == "dec" and "fetch" not in sys.argv:
    _F = json.load(open(OUT + "/dec1h_fund.json")); W.fund = lambda s: (np.array([x[0] for x in _F[s]]), np.array([x[1] for x in _F[s]]))


def main():
    if "fetch" in sys.argv: return fetch()
    with ProcessPoolExecutor(6) as ex: R = [y for x in ex.map(W.sym, range(len(W.J["syms"])), chunksize=8) for y in x if y[0] == "R"]
    C = {}
    lo, hi = (1796083200, 1.9e9) if MODE == "dec" else (1704067200, 1796083200 - 4 * 86400)
    for x in R:
        if lo <= x[4] < hi: C.setdefault(x[1:4], []).append(x)
    me = (3, .5, 3); print("후보", W.show(W.stat(C[me])) if len(C.get(me, [])) > 5 else C.get(me))
    if MODE == "dec":
        for x in sorted(C.get(me, []), key=lambda x: x[4]): print("  ", time.strftime("%m-%d %H", time.localtime(x[4])), x[6], f"{x[7]*100:+.1f}%")
        v = [x[7] for x in C.get(me, []) if x[6] != "MAGMAUSDT"]; print("MAGMA 빼면", len(v), f"{np.mean(v)*100:+.2f}%" if v else "")
    else: print("해마다", {y: f"{np.mean([x[7] for x in C[me] if 1970 + x[4] / 31556952 // 1 == y])*100:+.2f}" for y in (2024, 2025, 2026)})
    nb = [(k, np.mean([x[7] for x in v]), len(v)) for k, v in C.items() if k[1] in (.4, .6, .7, .9)]; print("이웃", len(nb), "플러스", sum(m > 0 for _, m, _ in nb), "중앙", f"{np.median([m for _, m, _ in nb])*100:+.2f}%")
    for G in W.GS: print("  ", G, {X: " ".join(f"{np.mean([x[7] for x in C[(G, X, m)]])*100:+.1f}" if (G, X, m) in C else "-" for m in range(4)) + f" ({len(C.get((G, X, 0), []))})" for X in W.XS["R"]})


if __name__ == "__main__": main()
