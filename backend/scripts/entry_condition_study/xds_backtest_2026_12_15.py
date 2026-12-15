"""Fix 557 백테스트 · 파라미터 최적화 · 워크포워드 · 오진입 분석 (기획서 15·16장) — 연구 전용, 주문 없음.

자료: cache_1h_old + cache_1h_all (1시간봉, 2024-12 ~ 2026-12-03, 현재 상장 종목 = 생존 편향) → 4시간봉으로 묶어 신호, 청산은 1시간봉.
비용: 수수료(시장가 0.05%·지정가 0.02%) · 슬리피지 0.05% · 펀딩비(cache_funding_vision 하루 합, 없으면 SHORT −0.03%/일 가정) · 강제청산(시가가 청산가를 넘으면 증거금 전부).
기간: 학습 ~2025-08 · 검증 2025-09~2026-02 · 최종 시험 2026-03~ (최종은 고른 설정을 한 번만 대 본다).
과최적화 방지: 학습에서 고른 설정을 검증·시험에 그대로 · 워크포워드(4구간, 앞만 보고 고름) · 같은 시각 아무 코인 SHORT 대조.

실행: py -3.14 -X utf8 xds_backtest_2026_12_15.py [표본 수 기본 40]  → 결과 xds_result_2026_12_15.json · .md"""
from __future__ import annotations

import copy, glob, json, math, os, random, sys, time
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.join(HERE, "..", ".."))
from app.services.xds import config as XC, engine as XE, indicators as XI, risk as XR  # noqa: E402

H1 = 3_600_000; H4 = 4 * H1
ms = lambda s: int(datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)   # noqa: E731
TRAIN_END, VALID_END = ms("2025-09-01"), ms("2026-03-01")
FOLDS = [(ms("2025-09-01"), ms("2026-01-01")), (ms("2026-01-01"), ms("2026-05-01")), (ms("2026-05-01"), ms("2026-09-01")), (ms("2026-09-01"), ms("2027-01-01"))]
GRID = {  # 기획서 15장 비교값 verbatim
    "overheat": [60, 70, 75, 80, 90], "exhaustion": [50, 60, 65, 75, 85], "vr": [2, 3, 5, 7, 10], "rsi_peak": [70, 75, 80, 85, 90],
    "rsi_drop": [5, 10, 15, 20], "macd_decl": [10, 20, 30, 40, 50], "macd_bars": [1, 2, 3, 4], "cci_peak": [100, 150, 180, 200, 250],
    "cci_drop": [50, 80, 100, 150], "obv_retr": [10, 20, 30, 40, 50], "mid_gap": [5, 10, 15, 20, 30], "wick": [0.3, 0.4, 0.5, 0.6],
    "stop_atr": [0.3, 0.5, 0.7, 1.0], "min_rr": [1.5, 2, 2.5, 3], "event_h": [12, 24, 48, 72]}


def apply(p: dict) -> dict:
    """15장 변수 → 설정 덮어쓰기 dict."""
    o = {"strategies": {k: {"peak_overheat": p["overheat"], "exhaustion": p["exhaustion"]} for k in "ABC"},
         "gates": {"vr_peak_min": p["vr"], "rsi6_peak_min": p["rsi_peak"], "cci_peak_min": p["cci_peak"], "mid_gap_peak_min": p["mid_gap"]},
         "exhaustion": {"rsi_drop": p["rsi_drop"], "macd_decline_pct": p["macd_decl"], "macd_down_bars": p["macd_bars"],
                        "cci_drop": p["cci_drop"], "obv_retr_pct": p["obv_retr"], "wick": p["wick"]},
         "risk": {"stop_atr": p["stop_atr"]}, "filters": {"min_rr": p["min_rr"]}, "event_hours": p["event_h"],
         "state": {"overheated": min(60, p["overheat"])}}
    o["strategies"]["A"].update(hist_decline=p["macd_decl"], rsi_drop=p["rsi_drop"], wick=p["wick"]); o["strategies"]["B"]["hist_decline"] = p["macd_decl"]
    return o


def variants(n_rand: int, seed: int = 557) -> list[tuple[str, dict]]:
    V = [("기본(기획서 값)", {}), ("기본·손익비 필터 끔", {"filters": {"min_rr": 0}}),
         ("기본·손익비 목표=급등 시작가", {"filters": {"rr_target": "event_start"}}),
         ("기본·꼬리(고가) 기준 과열", {"wick_based_extension": True}),
         ("기본·꼬리 기준·손익비 끔", {"wick_based_extension": True, "filters": {"min_rr": 0}}),
         ("중복 제거: OBV 0·CCI 0(가격·거래량·RSI·볼밴 +5)", {"overheat_weights": {"obv": 0, "cci": 0, "price": 25, "volume": 20, "rsi": 20, "bb": 20}}),
         ("중복 제거: OBV 0·CCI 0·손익비 끔", {"overheat_weights": {"obv": 0, "cci": 0, "price": 25, "volume": 20, "rsi": 20, "bb": 20}, "filters": {"min_rr": 0}})]
    rnd = random.Random(seed)
    for k in range(n_rand):
        p = {g: rnd.choice(v) for g, v in GRID.items()}
        ov = apply(p)
        if rnd.random() < 0.5:
            ov["filters"]["min_rr"] = 0                            # 손익비 필터가 거의 모두 막아 절반은 끈 채로 비교
        if rnd.random() < 0.3:
            ov["wick_based_extension"] = True
        V.append((f"표본{k + 1:02d} " + json.dumps(p, separators=(",", ":")) + (" rr끔" if ov["filters"]["min_rr"] == 0 else "") + (" 꼬리" if ov.get("wick_based_extension") else ""), ov))
    return V


def load(sym: str):
    m = {}
    for d in ("cache_1h_old", "cache_1h_all"):
        p = os.path.join(HERE, d, sym + ".json")
        if os.path.exists(p):
            for x in json.load(open(p)):
                m[int(x[0])] = [float(y) for y in x[1:6]]
    t = np.array(sorted(m), dtype=np.int64); a = np.array([m[k] for k in t]) if len(t) else np.zeros((0, 5))
    return t, a


def to4h(t1, a1):
    k = t1 // H4; out_t, out, first = [], [], []
    i = 0
    while i < len(t1):
        j = i
        while j < len(t1) and k[j] == k[i]:
            j += 1
        if j - i == 4 and t1[i] == k[i] * H4:
            b = a1[i:j]; out_t.append(int(k[i] * H4)); first.append(i)
            out.append([b[0, 0], b[:, 1].max(), b[:, 2].min(), b[-1, 3], b[:, 4].sum()])
        i = j
    return np.array(out_t, dtype=np.int64), np.array(out), np.array(first)


_BTC = None


def btc_ret24(t4):
    global _BTC
    if _BTC is None:
        bt, ba = load("BTCUSDT"); b4t, b4, _ = to4h(bt, ba); _BTC = dict(zip(b4t.tolist(), b4[:, 3].tolist()))
    c = np.array([_BTC.get(int(x), np.nan) for x in t4]); p = np.array([_BTC.get(int(x) - 6 * H4, np.nan) for x in t4])
    return c / p - 1


def funding(sym):
    p = os.path.join(HERE, "cache_funding_vision", sym + ".json")
    return {int(k): float(v) for k, v in json.load(open(p)).items()} if os.path.exists(p) else {}


def one_symbol(args):
    """한 종목 × 모든 설정 → 거래 목록 (설정 번호 포함)."""
    sym, V = args
    t1, a1 = load(sym)
    if len(t1) < 24 * 30:
        return sym, []
    t4, b4, first = to4h(t1, a1)
    if len(t4) < 120:
        return sym, []
    fund = funding(sym); day = t4 // 86_400_000 * 86_400_000
    ext = {"btc_ret24": btc_ret24(t4), "funding_prev_day": np.array([fund.get(int(d - 86_400_000), np.nan) for d in day])}
    X0 = {False: XI.compute(*b4.T)}
    out = []
    for vi, (_, ov) in enumerate(V):
        cfg = XC.load(ov); wb = bool(cfg["wick_based_extension"])
        if wb not in X0:
            X0[wb] = XI.compute(*b4.T, wick_based=True)
        sig, _, _ = XE.run(X0[wb], t4, cfg, ext)
        busy = {}
        for s in sig:
            if s["blocked"] or s["i"] + 1 >= len(t4) or int(t4[s["i"] + 1]) != int(t4[s["i"]]) + H4:
                continue                                           # 다음 4시간 구간이 비어 있으면 늦은 진입 대신 제외
            k0 = int(first[s["i"] + 1]); et = int(t1[k0])
            if busy.get(s["strategy"], 0) > et:
                continue
            stop = s["event_high"] + s["atr"] * cfg["risk"]["stop_atr"]
            r = XR.simulate(t1, a1, k0, float(a1[k0, 0]), stop, s["atr"], cfg, fund)
            if r is None or "skip" in r:
                continue
            busy[s["strategy"]] = r["exit_t"]
            out.append({"v": vi, "sym": sym, "st": s["strategy"], "t": et, "delay": s["i"] - s["event_hi_i"], "pnl": r["pnl"], "R": r["R_mult"],
                        "x": r["exit_t"], "why": r["why"], "tp": r["tp_hits"], "liq": r["liquidated"], "fund": r["funding"], "mae": r["mae_pct"], "mfe": r["mfe_pct"],
                        "stop_pct": (stop / r["entry"] - 1) * 100,
                        "f": {k: (round(s[k], 4) if isinstance(s[k], float) and not math.isnan(s[k]) else None) for k in
                              ("peak_overheat", "exhaustion", "hist_decline", "rsi6_peak", "rsi6", "cci_peak", "vr_peak", "mid_gap_peak", "upper_wick", "pump_24")}
                        | {"flags": [k for k, on in s["exh_flags"].items() if on]}})
    return sym, out


def metrics(tr: list) -> dict:
    if not tr:
        return {"n": 0}
    tr = sorted(tr, key=lambda z: z["t"]); p = np.array([z["pnl"] for z in tr]); R = np.array([z["R"] for z in tr])
    w = p[p > 0]; l = p[p <= 0]; cum = np.cumsum(p); dd = float((cum - np.maximum.accumulate(np.maximum(cum, 0))).min())
    sd = R.std(ddof=1) if len(R) > 1 else float("nan"); dn = R[R < 0].std(ddof=1) if (R < 0).sum() > 1 else float("nan")
    return {"n": len(p), "win": round(len(w) / len(p) * 100, 1), "pf": round(w.sum() / -l.sum(), 2) if l.sum() < 0 else None,
            "exp": round(p.mean(), 2), "expR": round(R.mean(), 3), "net": round(p.sum(), 0), "mdd": round(dd, 0),
            "sharpe": round(R.mean() / sd, 3) if sd == sd and sd > 0 else None, "sortino": round(R.mean() / dn, 3) if dn == dn and dn > 0 else None,
            "mae": round(float(np.mean([z["mae"] for z in tr])), 2), "mfe": round(float(np.mean([z["mfe"] for z in tr])), 2),
            "delay": round(float(np.mean([z["delay"] for z in tr])), 2), "false": round(float(np.mean([z["tp"] == 0 for z in tr])) * 100, 1),
            "liq": int(sum(z["liq"] for z in tr)), "fund": round(float(sum(z["fund"] for z in tr)), 0)}


def seg(tr, a=None, b=None):
    return [z for z in tr if (a is None or z["t"] >= a) and (b is None or z["t"] < b)]


def baseline(trades, D, cfg, rng):
    """같은 시각 아무 코인 SHORT · 같은 손절 거리(%)·같은 사다리 → 시장 방향 효과 대조."""
    out = []; keys = sorted(D)
    for z in trades:
        for s2 in rng.sample(keys, 2):
            t1, a1 = D[s2]; k = int(np.searchsorted(t1, z["t"]))
            if s2 == z["sym"] or k >= len(t1) or t1[k] != z["t"]:
                continue
            e = float(a1[k, 0]); r = XR.simulate(t1, a1, k, e, e * (1 - cfg["risk"]["slippage"]) * (1 + z["stop_pct"] / 100), e * z["stop_pct"] / 100 / 3, cfg, funding(s2))
            if r and "skip" not in r:
                out.append({**z, "pnl": r["pnl"], "R": r["R_mult"], "tp": r["tp_hits"], "liq": r["liquidated"], "fund": r["funding"], "mae": r["mae_pct"],
                            "mfe": r["mfe_pct"], "sym": s2, "x": r["exit_t"], "why": r["why"], "stop_pct": (r["stop"] / r["entry"] - 1) * 100})
    return out


if __name__ == "__main__":
    n_rand = int(sys.argv[1]) if len(sys.argv) > 1 else 40
    syms = sorted({os.path.basename(p)[:-5] for d in ("cache_1h_old", "cache_1h_all") for p in glob.glob(os.path.join(HERE, d, "*.json"))} - {"BTCUSDT"})
    V = variants(n_rand); t0 = time.time(); T = []
    with ProcessPoolExecutor(max_workers=max(2, (os.cpu_count() or 4) - 2)) as ex:
        for k, (s, tr) in enumerate(ex.map(one_symbol, [(s, V) for s in syms], chunksize=4)):
            T += tr
            if k % 100 == 0:
                print(f"{k}/{len(syms)} 종목 · 거래 {len(T)} · {time.time() - t0:.0f}초", flush=True)
    json.dump({"variants": [v[0] for v in V], "trades": T}, open(os.path.join(HERE, "xds_trades_2026_12_15.json"), "w"))
    print("거래 저장", len(T), f"{time.time() - t0:.0f}초")
