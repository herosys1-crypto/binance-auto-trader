"""여러 코인 분산 LONG·SHORT 바구니 — 사전등록 시험 (2026-12-27 사장님 「모든걸 차트와 가상매매를 그리고 그림자분석을 통해서 수익을
안정적으로 만들수 있는 로직을 만들어줘」). 연구 전용 — 주문·키 없음. 숫자는 모두 Claude가 정함(문헌의 흔한 값 · 결과를 보고 고르지 않음).

왜: 한 종목 진입 자리 규칙 60여 개는 무작위와 같았다(판정 노트 12/01·12/17·12/22). 횡단면·추세 바구니는 시험한 적이 없다.
자료: cache_daily_vision 일봉(2020~2026-10-21 · 상장폐지 포함). 코인 아닌 계약(주식·금속·지수)·스테이블 제외.
체결: d일 마감까지로 비중을 정하고 d+1일 시가에 맞춘다 → 수익 = d+1 시가 → d+2 시가(마지막 봉은 종가 청산).
대상: 상장 130일 이상 · 최근 30일 거래대금 중앙값 순위(그날까지의 자료) · 1,000만 USDT 이상.
묶음(3개 · 변형 없음):
  T 추세  : 상위 30종목 · 20/60/120일 수익 부호의 평균 × 1/변동성30
  M 상대강도: 상위 60종목 · 14·28일 수익 순위 평균 · 위 20% LONG / 아래 20% SHORT · 1/변동성30 · 양쪽 금액 같게 · 7일에 나눠 교체
  X 복권 회피: 상위 60종목 · 28일 최대 하루 상승률과 변동성30 순위 평균 · 낮은 20% LONG / 높은 20% SHORT · 나머지는 M 과 같음
  E = 세 묶음 똑같이 1/3 (★ 주 가설 — 판정은 E 로만. T·M·X 는 참고)
크기: 각 묶음을 최근 60일 자기 변동성으로 연 15% 에 맞춤 · 총 노출 2배 이하(E 는 세 묶음 합).
비용: 한 쪽 0.10%(수수료 0.05 + 미끄러짐 0.05) · 펀딩 = 캐시 실제값, 없으면 LONG 하루 0.03% 지불·SHORT 수취 0(불리하게).
합격(E · 전부 충족):
  P1 2021~22 · 2023~24 · 2025~26 세 구간 모두 순수익 > 0
  P2 전체 샤프 ≥ 0.8      P3 20일 묶음 부트스트랩 연수익 90% 구간 하한 > 0
  P4 최대 낙폭 ≤ 25%      P5 이긴 달 ≥ 58%
  P6 비용 2배에서도, 체결 하루 늦어도 전체 순수익 > 0 · 샤프 ≥ 0.5
  P7 상위 3종목 기여를 빼도 전체 > 0
떨어지면 값을 바꿔 다시 고르지 않는다. 붙어도 다음은 그림자(가상)이고 실주문은 사장님 승인.
"""
from __future__ import annotations

import glob
import json
import os
import urllib.request

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
DAY = 86_400_000
OUT = os.path.join(HERE, "basket_ls_study_2026_12_27.json")
KINDS = os.path.join(HERE, "basket_ls_noncoin_2026_12_27.json")
STABLE = {"USDCUSDT", "BUSDUSDT", "TUSDUSDT", "FDUSDUSDT", "USDPUSDT", "BTCDOMUSDT", "DEFIUSDT", "FOOTBALLUSDT", "BLUEBIRDUSDT", "BTCSTUSDT"}
VT, CAP, YEAR = 0.15, 2.0, 365


def noncoin() -> set:
    if not os.path.exists(KINDS):
        x = json.load(urllib.request.urlopen("https://fapi.binance.com/fapi/v1/exchangeInfo", timeout=30))
        json.dump(sorted(s["symbol"] for s in x["symbols"] if s.get("underlyingType") != "COIN"), open(KINDS, "w"))
    return set(json.load(open(KINDS)))


def panel():
    bad = noncoin() | STABLE
    raw = {}
    for f in glob.glob(os.path.join(HERE, "cache_daily_vision", "*_1d.json")):
        s = os.path.basename(f)[:-8]
        if s.endswith("USDT") and s not in bad:
            r = json.load(open(f))
            if len(r) > 130:
                raw[s] = r
    syms = sorted(raw)
    t0 = min(int(r[0][0]) for r in raw.values()) // DAY
    n = max(int(r[-1][0]) for r in raw.values()) // DAY - t0 + 1
    O, C, Q = (np.full((n, len(syms)), np.nan) for _ in range(3))
    for j, s in enumerate(syms):
        for b in raw[s]:
            i = int(b[0]) // DAY - t0
            O[i, j], C[i, j], Q[i, j] = float(b[1]), float(b[4]), float(b[7])
    F = np.full_like(C, np.nan)
    for j, s in enumerate(syms):
        p = os.path.join(HERE, "cache_funding_vision", s + ".json")
        if os.path.exists(p):
            for k, v in json.load(open(p)).items():
                i = int(k) // DAY - t0
                if 0 <= i < n:
                    F[i, j] = float(v)
    return syms, t0, O, C, Q, F


def rmean(a, w, fn):
    out = np.full_like(a, np.nan)
    v = np.lib.stride_tricks.sliding_window_view(a, w, axis=0)
    with np.errstate(all="ignore"):
        out[w - 1:] = fn(v, axis=-1)
    return out


def rank01(x):
    r = np.full(len(x), np.nan)
    ok = np.where(np.isfinite(x))[0]
    r[ok[np.argsort(x[ok], kind="stable")]] = np.arange(len(ok)) / max(len(ok) - 1, 1)
    return r


def raw_weights(C, Q):
    n, m = C.shape
    R = np.full_like(C, np.nan)
    R[1:] = C[1:] / C[:-1] - 1
    vol = rmean(R, 30, np.std)
    liq = rmean(Q, 30, np.median)
    mx = rmean(R, 28, np.max)
    age = np.cumsum(np.isfinite(C), axis=0)

    def mom(k):
        z = np.full_like(C, np.nan)
        z[k:] = C[k:] / C[:-k] - 1
        return z
    m14, m20, m28, m60, m120 = (mom(k) for k in (14, 20, 28, 60, 120))
    W = {k: np.zeros((n, m)) for k in "TMX"}
    for i in range(130, n):
        ok = np.isfinite(C[i]) & np.isfinite(vol[i]) & (vol[i] > 0.003) & (age[i] >= 130) & (liq[i] >= 1e7) & np.isfinite(m120[i]) & np.isfinite(m60[i]) & np.isfinite(m20[i])      # 뒤 둘 = 첫 실행 NaN 수정(봉이 빠진 종목) · 규칙·기준 그대로
        ids = np.where(ok)[0]
        if len(ids) < 15:
            continue
        ids = ids[np.argsort(-liq[i, ids], kind="stable")]
        a = ids[:30]
        s = (np.sign(m20[i, a]) + np.sign(m60[i, a]) + np.sign(m120[i, a])) / 3
        w = s / vol[i, a]
        W["T"][i, a] = w / np.sum(1 / vol[i, a])
        b = ids[:60]
        k = max(3, int(round(len(b) * 0.2)))
        for name, sc in (("M", rank01(m14[i, b]) + rank01(m28[i, b])), ("X", -(rank01(mx[i, b]) + rank01(vol[i, b])))):
            o = np.argsort(sc, kind="stable")
            for side, g in ((1, b[o[-k:]]), (-1, b[o[:k]])):
                iv = 1 / vol[i, g]
                W[name][i, g] += side * iv / iv.sum() / 2
    for name in "MX":                                       # 7일에 나눠 교체
        c = np.cumsum(W[name], axis=0)
        W[name][7:] = (c[7:] - c[:-7]) / 7
    return W


def pnl(W, O, C, F, cost, delay):
    """비중 W[i](i일 마감 결정) → i+1+delay 시가부터 하루. 반환 (일수익, 종목별 기여, 총노출)."""
    n, m = W.shape
    G = np.zeros((n, m))
    nxt = np.full_like(O, np.nan)
    nxt[:-1] = O[1:]
    nxt = np.where(np.isfinite(nxt), nxt, C)                # 다음 시가가 없으면(상폐) 그날 종가로 청산
    ret = np.nan_to_num(nxt / O - 1)
    H = np.zeros((n, m))
    H[1 + delay:] = W[:n - 1 - delay]
    H = np.where(np.isfinite(O), H, 0)
    turn = np.abs(np.diff(H, axis=0, prepend=np.zeros((1, m))))
    fund = np.where(np.isfinite(F), H * np.nan_to_num(F), np.maximum(H, 0) * 0.0003)
    G = H * ret - turn * cost - fund
    return G.sum(1), G, H


def scaled(W, O, C, F, cost, delay):
    r0, _, _ = pnl(W, O, C, F, 0.0, 0)
    n = len(r0)
    k = np.zeros(n)
    for i in range(200, n):
        x = r0[i - 60:i]                                    # i일 시가까지 끝난 수익만 (i-1 행 = i 시가에 확정)
        sd = x.std() * np.sqrt(YEAR)
        k[i] = VT / sd if sd > 0 else 0
    g = np.abs(W).sum(1)
    k = np.minimum(k, np.where(g > 0, CAP / np.maximum(g, 1e-9), 0))
    return W * k[:, None]


def dd(r):
    e = np.cumprod(1 + r)
    return float((1 - e / np.maximum.accumulate(np.maximum(e, 1))).max())


def stats(r, days, t0):
    d = (days + t0).astype("datetime64[D]")
    mon = d.astype("datetime64[M]")
    ms = np.array([np.prod(1 + r[mon == x]) - 1 for x in np.unique(mon)])
    yr = d.astype("datetime64[Y]")
    return {"ann": round(float(r.mean() * YEAR), 4), "vol": round(float(r.std() * YEAR ** 0.5), 4), "sharpe": round(float(r.mean() / r.std() * YEAR ** 0.5), 2),
            "maxdd": round(dd(r), 4), "win_month": round(float((ms > 0).mean()), 3), "worst_month": round(float(ms.min()), 4), "worst_day": round(float(r.min()), 4),
            "years": {str(y): round(float(np.prod(1 + r[yr == y]) - 1), 4) for y in np.unique(yr)}}


def boot(r, B=4000, L=20):
    g = np.random.default_rng(20261227)
    n = len(r)
    st = g.integers(0, n - L, size=(B, n // L + 1))
    m = np.array([np.concatenate([r[s:s + L] for s in row])[:n].mean() for row in st]) * YEAR
    return [round(float(x), 4) for x in np.percentile(m, [5, 95])]


def main():
    syms, t0, O, C, Q, F = panel()
    W = raw_weights(C, Q)
    n = len(C)
    start = int(np.datetime64("2021-01-01").astype("datetime64[D]").astype(int)) - t0
    days = np.arange(start, n)
    res = {"symbols": len(syms), "from": "2021-01-01", "to": str(np.datetime64(int(t0 + n - 1), "D"))}
    runs = {}
    for tag, cost, delay in (("base", 0.001, 0), ("cost2x", 0.002, 0), ("delay1", 0.001, 1)):
        S = {k: scaled(W[k], O, C, F, cost, delay) for k in "TMX"}
        S["E"] = sum(S[k] for k in "TMX") / 3
        runs[tag] = {k: pnl(S[k], O, C, F, cost, delay) for k in "TMXE"}
        res[tag] = {k: stats(runs[tag][k][0][days], days, t0) for k in "TMXE"}
    r, G, H = runs["base"]["E"]
    e = r[days]
    res["boot90_ann"] = {k: boot(runs["base"][k][0][days]) for k in "TMXE"}
    by = G[days].sum(0)
    top = np.argsort(-by)[:3]
    res["top3"] = {syms[j]: round(float(by[j]), 4) for j in top}
    res["sum_all"], res["sum_wo_top3"] = round(float(by.sum()), 4), round(float(by.sum() - by[top].sum()), 4)
    res["gross_mean"], res["gross_max"], res["net_mean"] = (round(float(x), 3) for x in (np.abs(H[days]).sum(1).mean(), np.abs(H[days]).sum(1).max(), H[days].sum(1).mean()))
    res["turnover_day"] = round(float(np.abs(np.diff(H[days], axis=0)).sum(1).mean()), 4)
    res["names_mean"] = round(float((np.abs(H[days]) > 1e-5).sum(1).mean()), 1)
    held = np.abs(H[days])
    res["funding_known"] = round(float(held[np.isfinite(F[days])].sum() / held.sum()), 3)
    j = syms.index("BTCUSDT")
    btc = np.nan_to_num(np.append(O[1:, j], C[-1, j]) / O[:, j] - 1)[days]
    res["btc"] = stats(btc, days, t0)
    res["corr_btc"] = round(float(np.corrcoef(e, btc)[0, 1]), 3)
    res["corr"] = np.round(np.corrcoef([runs["base"][k][0][days] for k in "TMX"]), 2).tolist()
    y = (days + t0).astype("datetime64[D]").astype("datetime64[Y]").astype(int) + 1970
    seg = {a: round(float(np.prod(1 + e[(y >= lo) & (y <= hi)]) - 1), 4) for a, lo, hi in (("2021-22", 2021, 2022), ("2023-24", 2023, 2024), ("2025-26", 2025, 2026))}
    b = res["base"]["E"]
    res["segments_E"] = seg
    res["pass"] = {"P1": all(v > 0 for v in seg.values()), "P2": b["sharpe"] >= 0.8, "P3": res["boot90_ann"]["E"][0] > 0, "P4": b["maxdd"] <= 0.25,
                   "P5": b["win_month"] >= 0.58, "P6": all(res[t]["E"]["ann"] > 0 and res[t]["E"]["sharpe"] >= 0.5 for t in ("cost2x", "delay1")),
                   "P7": res["sum_wo_top3"] > 0}
    json.dump(res, open(OUT, "w"), ensure_ascii=False, indent=1)
    print(json.dumps(res, ensure_ascii=False))


if __name__ == "__main__":
    main()
