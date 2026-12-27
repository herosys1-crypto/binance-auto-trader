"""돌파 진입 + 따라가는 손절 청산(LONG·SHORT 대칭) — 사전등록 시험 (2026-12-27 사장님 「포지션 진입과 청산을 활용해서 수익을
안정적으로 만들수 있으면 그것도 좋아」). 연구 전용 — 주문·키 없음. 숫자는 모두 Claude가 정함(터틀 규칙의 흔한 값 · 결과를 보고 고르지 않음).

⚠️ 같은 일봉으로 추세 바구니(basket_ls_study T: 샤프 0.65)를 이미 본 뒤의 시험이라 완전히 안 본 자료는 아니다
   → 어느 연구에도 안 쓴 꼬리(2026-10-20 ~ 12-26)를 새로 받아 두 방식 모두 따로 보고한다(두 달이라 판정에는 안 쓰고 참고).
대상: basket_ls_study 와 같음(코인만 · 상장 130일 · 거래대금 상위 30 · 1,000만 USDT 이상).
진입: d일 종가가 직전 N일 최고 종가 위 & 종가 > 100일 평균 → LONG · 반대는 SHORT · d+1 시가 체결. N = 20 과 55 를 따로 한 벌씩.
손절·청산: 첫 손절 = 진입 전 종가 ∓ 3×ATR20 · 매일 마감 뒤 유리한 종가 기준 3×ATR20 으로만 따라간다(뒤로 안 물림) · 장중 닿으면 그 값(갭이면 시가) · 익절선 없음.
크기: 한 벌에 자본의 0.25% 위험(= 손절폭으로 나눔) · 한 벌 명목 ≤ 자본 10% · 방향별 최대 16벌 · 총 명목 ≤ 자본 2배 · 추가매수·물타기 없음.
비용: 한 쪽 0.10% + 손절 체결 0.10% 더 · 펀딩 = basket_ls_study 와 같은 불리한 가정.
합격(전부): P1 세 구간 모두 > 0 · P2 샤프 ≥ 0.8 · P3 부트스트랩 연수익 90% 하한 > 0 · P4 낙폭 ≤ 25% · P5 이긴 달 ≥ 58%
  · P6 비용 2배·하루 늦은 체결에서도 > 0 & 샤프 ≥ 0.5 · P7 상위 3종목 빼도 > 0.
참고(판정 아님): 이 방식 + 바구니 M·X 를 1/3 씩.
"""
from __future__ import annotations

import glob
import json
import os
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import numpy as np

import basket_ls_study_2026_12_27 as B

HERE = os.path.dirname(os.path.abspath(__file__))
TAIL = os.path.join(HERE, "cache_daily_tail_2026_12")
OUT = os.path.join(HERE, "breakout_trail_study_2026_12_27.json")
RISK, NOTIONAL, SIDE_MAX, GROSS, K_ATR = 0.0025, 0.10, 16, 2.0, 3.0


def fetch_tail():
    os.makedirs(TAIL, exist_ok=True)
    x = json.load(urllib.request.urlopen("https://fapi.binance.com/fapi/v1/exchangeInfo", timeout=30))
    live = {s["symbol"] for s in x["symbols"]}
    todo = [s for f in glob.glob(os.path.join(HERE, "cache_daily_vision", "*_1d.json")) if (s := os.path.basename(f)[:-8]) in live
            and not os.path.exists(os.path.join(TAIL, s + ".json"))]

    def one(s):
        try:
            u = f"https://fapi.binance.com/fapi/v1/klines?symbol={s}&interval=1d&startTime=1792281600000&limit=99"
            r = json.load(urllib.request.urlopen(u, timeout=20))
            json.dump([b for b in r if int(b[6]) < time.time() * 1000], open(os.path.join(TAIL, s + ".json"), "w"))
        except Exception as e:  # noqa: BLE001
            return type(e).__name__
        return "ok"
    with ThreadPoolExecutor(8) as ex:
        out = list(ex.map(one, todo))
    print("tail", len(todo), {k: out.count(k) for k in set(out)}, file=sys.stderr)


def panel(tail: bool):
    syms, t0, O, C, Q, F = B.panel()
    n0 = len(C)
    n = n0
    ext = {}
    if tail:
        for j, s in enumerate(syms):
            p = os.path.join(TAIL, s + ".json")
            if os.path.exists(p):
                ext[j] = json.load(open(p))
                if ext[j]:
                    n = max(n, int(ext[j][-1][0]) // B.DAY - t0 + 1)
    grow = lambda a: np.vstack([a, np.full((n - n0, a.shape[1]), np.nan)])  # noqa: E731
    O, C, Q, F = (grow(a) for a in (O, C, Q, F))
    Hi, Lo = np.full_like(C, np.nan), np.full_like(C, np.nan)
    for j, s in enumerate(syms):
        for b in json.load(open(os.path.join(HERE, "cache_daily_vision", s + "_1d.json"))) + ext.get(j, []):
            i = int(b[0]) // B.DAY - t0
            O[i, j], Hi[i, j], Lo[i, j], C[i, j], Q[i, j] = float(b[1]), float(b[2]), float(b[3]), float(b[4]), float(b[7])
    return syms, t0, O, Hi, Lo, C, Q, F


def simulate(O, Hi, Lo, C, Q, F, start, cost=0.001, delay=0):
    n, m = C.shape
    pc = np.vstack([np.full((1, m), np.nan), C[:-1]])
    atr = B.rmean(np.maximum(Hi - Lo, np.maximum(np.abs(Hi - pc), np.abs(Lo - pc))), 20, np.mean)
    liq, sma = B.rmean(Q, 30, np.median), B.rmean(C, 100, np.mean)
    age = np.cumsum(np.isfinite(C), axis=0)
    hh = {k: B.rmean(C, k, np.max) for k in (20, 55)}
    ll = {k: B.rmean(C, k, np.min) for k in (20, 55)}
    eq, pos, trades = 1.0, {}, []
    ret, by, gross = np.zeros(n), np.zeros(m), np.zeros(n)
    pend = {}

    def book(j, x):
        nonlocal day
        day += x
        by[j] += x / eq0
    for i in range(start - 5, n):
        eq0, day = eq, 0.0
        # 1) 시가 진입
        for key, (side, dist) in pend.pop(i, {}).items():
            j = key[0]
            if key in pos or not np.isfinite(O[i, j]):
                continue
            if sum(p["side"] == side for p in pos.values()) >= SIDE_MAX:
                continue
            q = min(RISK / dist, NOTIONAL) * eq0
            if sum(p["qty"] * p["last"] for p in pos.values()) + q > GROSS * eq0:
                continue
            px = O[i, j]
            pos[key] = {"side": side, "qty": q / px, "entry": px, "last": px, "best": px, "stop": px * (1 - side * dist), "risk": q * dist, "pnl": -q * cost, "i": i}
            book(j, -q * cost)
        # 2) 장중 손절 · 평가
        for key in list(pos):
            p, j = pos[key], key[0]
            s = p["side"]
            dead = not np.isfinite(O[i, j])
            if dead:
                out = p["last"]
            else:
                hit = Lo[i, j] <= p["stop"] if s > 0 else Hi[i, j] >= p["stop"]
                gap = O[i, j] <= p["stop"] if s > 0 else O[i, j] >= p["stop"]
                out = (O[i, j] if gap else p["stop"]) if hit else None
            mark = out if out is not None else C[i, j]
            x = s * p["qty"] * (mark - p["last"])
            if not dead:
                f = F[i, j]
                x -= p["qty"] * p["last"] * (s * f if np.isfinite(f) else (0.0003 if s > 0 else 0.0))
            if out is not None:
                x -= p["qty"] * mark * cost * 2
            p["pnl"] += x
            book(j, x)
            p["last"] = mark
            if out is not None:
                trades.append((p["i"], i, j, s, p["pnl"] / p["risk"]))
                del pos[key]
            elif np.isfinite(atr[i, j]):
                p["best"] = max(p["best"], C[i, j]) if s > 0 else min(p["best"], C[i, j])
                t = p["best"] - s * K_ATR * atr[i, j]
                p["stop"] = max(p["stop"], t) if s > 0 else min(p["stop"], t)
        eq = eq0 + day
        ret[i] = eq / eq0 - 1
        gross[i] = sum(p["qty"] * p["last"] for p in pos.values()) / eq
        # 3) 마감 뒤 신호 → 다음 시가
        ok = np.isfinite(C[i]) & np.isfinite(atr[i]) & np.isfinite(sma[i]) & (age[i] >= 130) & (liq[i] >= 1e7)
        ids = np.where(ok)[0]
        ids = ids[np.argsort(-liq[i, ids], kind="stable")][:30]
        for j in ids:
            for k in (20, 55):
                if (j, k) in pos:
                    continue
                dist = K_ATR * atr[i, j] / C[i, j]
                if not 0.01 < dist < 0.9:
                    continue
                if C[i, j] > hh[k][i - 1, j] and C[i, j] > sma[i, j]:
                    pend.setdefault(i + 1 + delay, {})[(j, k)] = (1, dist)
                elif C[i, j] < ll[k][i - 1, j] and C[i, j] < sma[i, j]:
                    pend.setdefault(i + 1 + delay, {})[(j, k)] = (-1, dist)
    return ret, by, gross, trades


def main():
    fetch_tail()
    syms, t0, O, Hi, Lo, C, Q, F = panel(True)
    n = len(C)
    at = lambda s: int(np.datetime64(s, "D").astype(int)) - t0  # noqa: E731
    start, cut = at("2021-01-01"), at("2026-10-20")
    days, tail = np.arange(start, cut), np.arange(cut, n)
    res = {"to": str(np.datetime64(int(t0 + n - 1), "D"))}
    R = {}
    for tag, cost, delay in (("base", 0.001, 0), ("cost2x", 0.002, 0), ("delay1", 0.001, 1)):
        R[tag] = simulate(O, Hi, Lo, C, Q, F, start, cost, delay)
        res[tag] = B.stats(R[tag][0][days], days, t0)
    r, by, gross, tr = R["base"]
    y = (days + t0).astype("datetime64[D]").astype("datetime64[Y]").astype(int) + 1970
    seg = {a: round(float(np.prod(1 + r[days][(y >= lo) & (y <= hi)]) - 1), 4) for a, lo, hi in (("2021-22", 2021, 2022), ("2023-24", 2023, 2024), ("2025-26", 2025, 2026))}
    res["segments"], res["boot90_ann"] = seg, B.boot(r[days])
    o = np.argsort(-by)[:3]
    res["top3"], res["sum_all"], res["sum_wo_top3"] = {syms[j]: round(float(by[j]), 4) for j in o}, round(float(by.sum()), 4), round(float(by.sum() - by[o].sum()), 4)
    res["gross_mean"], res["gross_max"] = round(float(gross[days].mean()), 3), round(float(gross[days].max()), 3)
    for nm, f in (("all", lambda t: True), ("long", lambda t: t[3] > 0), ("short", lambda t: t[3] < 0)):
        x = np.array([t[4] for t in tr if f(t) and t[1] < cut])
        res["trades_" + nm] = {"n": len(x), "win": round(float((x > 0).mean()), 3), "avgR": round(float(x.mean()), 3), "avg_win": round(float(x[x > 0].mean()), 2),
                               "avg_loss": round(float(x[x <= 0].mean()), 2), "worst": round(float(x.min()), 2), "hold_days": round(float(np.mean([t[1] - t[0] for t in tr if f(t)])), 1)}
    b = res["base"]
    res["pass"] = {"P1": all(v > 0 for v in seg.values()), "P2": b["sharpe"] >= 0.8, "P3": res["boot90_ann"][0] > 0, "P4": b["maxdd"] <= 0.25, "P5": b["win_month"] >= 0.58,
                   "P6": all(res[t]["ann"] > 0 and res[t]["sharpe"] >= 0.5 for t in ("cost2x", "delay1")), "P7": res["sum_wo_top3"] > 0}
    W = B.raw_weights(C, Q)
    S = {k: B.scaled(W[k], O, C, F, 0.001, 0) for k in "TMX"}
    p = {k: B.pnl(S[k], O, C, F, 0.001, 0)[0] for k in "TMX"}
    p["E"] = B.pnl(sum(S.values()) / 3, O, C, F, 0.001, 0)[0]
    k = 0.15 / (r[days].std() * 365 ** 0.5)
    mix = (k * r + p["M"] + p["X"]) / 3
    res["ref_mix"] = B.stats(mix[days], days, t0)
    res["corr_T"] = round(float(np.corrcoef(r[days], p["T"][days])[0, 1]), 2)
    res["tail_10_20_on"] = {nm: {"ret": round(float(np.prod(1 + v[tail]) - 1), 4), "dd": round(B.dd(v[tail]), 4)} for nm, v in (("breakout", r), ("E", p["E"]), ("T", p["T"]), ("M", p["M"]), ("X", p["X"]))}
    json.dump(res, open(OUT, "w"), ensure_ascii=False, indent=1)
    for a, v in res.items():
        print(a, v)


if __name__ == "__main__":
    main()
