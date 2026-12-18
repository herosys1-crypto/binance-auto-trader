"""정점 구간(A)·첫 급락 뒤 반등 구간(B) SHORT 진입 시험 (2026-12-19 사장님 CLO 4시간봉 두 상자 「최소한 선택한 부분에서 진입하는 로직을 만들어줘」).
상자 ① 12/16 21시~12/17 05시 KST = 정점: RSI6 95+ · MACD 막대 아직 커짐 · 그런데 OBV·CCI 는 먼저 내려감(거래량 폭발 뒤 다이버전스)
상자 ② 12/17 21시~12/18 05시 KST = 첫 급락(0.04865) 뒤 반등 0.056~0.060 — 마지막 높은 자리
  A    정점 다이버전스: 13봉 상승 ≥ 1.5배 · RSI6 이번·직전 봉 ≥ 90 · 직전 3봉 안 거래량 ≥ 20봉 평균 10배
       · CCI < 직전 4봉 최고 · OBV < 직전 4봉 최고 · 4봉 고점 = 7일 고점 → 봉 종가 SHORT (CLO 12/17 01시 봉 0.06403)
  B    반등: 기준 신호(A·T전체·1번) 뒤 60봉 안에서 처음 종가 ≤ 기준 종가 × 0.80 (첫 급락) → 그 종가 × (1+b) 지정가 60봉
       b = 7·10·15% · 손절 = 기준 손절 그대로(SB) 또는 min(기준 손절, 지정가 × 1.15)(S15)
       (CLO: 기준 = T 12/17 09시 0.06477 → 급락 봉 12/17 17시 0.04865 → +7% 0.05206 · +15% 0.05595 둘 다 12/17 21시 봉에서 체결)
  A+B  A 진입 + 같은 구간 B(기준 A) 반 · 반
관리 FIX25 · STEP · 수수료 0.2% · 연구 전용 — 주문 없음. 숫자는 상자 두 개에서 읽은 것 = Claude가 정함(과적합 위험 → 두 기간).
"""
from __future__ import annotations
import json, os, random, sys
from multiprocessing import Pool
import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rebuild_harness_2026_12_17 as RH  # noqa: E402
from rebuild_vsx_2026_12_17 import bars4  # noqa: E402
import retry_short_1_vsh_2026_12_18 as RS  # noqa: E402
import turn_peak_short_2026_12_19 as TP  # noqa: E402
import turn_entry7_2026_12_19 as E7  # noqa: E402
from app.services import pump_flip as PF  # noqa: E402

P = PF.Params()
MGS = ("FIX25", "STEP")
WIN, DROP = 60, 0.20


def zone_a(b, i, ex):
    obv, cci, vx = ex
    if i < 42 or PF.gap_in(b, i - 42, i, P.max_gap) or b[i - 13]["c"] <= 0 or b[i - 1]["c"] / b[i - 13]["c"] < 1.5:
        return False
    if not ((b[i]["rsi6"] or 0) >= 90 and (b[i - 1]["rsi6"] or 0) >= 90):
        return False
    if not np.nanmax(vx[i - 3:i]) >= 10:
        return False
    if not (cci[i] < np.nanmax(cci[i - 4:i]) and obv[i] < obv[i - 4:i].max()):
        return False
    return max(x["h"] for x in b[i - 3:i + 1]) >= max(x["h"] for x in b[i - 42:i - 3])


def run_sym(sym):
    z = RH.load(sym)
    if z is None or sym == "BTCUSDT":
        return []
    t4, v4 = bars4(*z)
    n = len(t4)
    if n <= 100:
        return []
    o, h, l, c, vol = v4.T
    b4 = PF.indicators([{"t": int(tt), "o": r[0], "h": r[1], "l": r[2], "c": r[3]} for tt, r in zip(t4, v4)])
    ex = TP.extras(v4)
    tr = np.maximum(h[1:], c[:-1]) - np.minimum(l[1:], c[:-1])
    atr = np.r_[np.nan, RH.roll(tr, 14, np.mean)]; atr = np.where(np.isfinite(atr), atr, h - l)
    q24 = RH.roll(vol * c, 6, np.sum)
    mon = t4 // (30 * 24 * RH.H)
    rng = random.Random(n)
    out = []
    bases = {"A": lambda i: zone_a(b4, i, ex), "T전체": lambda i: TP.turn(b4, i, ex, 1.5, True), "1번": lambda i: PF.is_peak_signal(b4, i, P)}
    for bn, fn in bases.items():
        nxt = {}
        for i in range(42, n - 2):
            if not (q24[i] >= RH.LIQ) or not fn(i):
                continue
            hi7 = h[i - 42:i + 1].max()
            sl = min(hi7 * (1 + P.short_peak_buf), c[i] * (1 + P.short_max_sl))
            k = next((q for q in range(i + 1, min(i + WIN, n - 2)) if c[q] <= c[i] * (1 - DROP)), None)
            arms = {}
            if bn == "A":
                arms["A"] = [(c[i], i, sl)]
            if k is not None:
                for bb in (0.07, 0.10, 0.15):
                    lim = c[k] * (1 + bb)
                    j = E7.fill_after(h, k + 1, lim, n)
                    if j is None:
                        continue
                    arms[f"B{int(bb * 100)}/SB"] = [(lim, j, sl)]
                    arms[f"B{int(bb * 100)}/S15"] = [(lim, j, min(sl, lim * 1.15))]
                    if bn == "A" and bb == 0.10:
                        arms["A+B10/S15"] = [(c[i], i, sl), (lim, j, min(sl, lim * 1.15))]
            for mg in MGS:
                for arm, ls in arms.items():
                    key = (arm, mg)
                    if i < nxt.get(key, 0):
                        continue
                    w = 0.5 if len(ls) > 1 else 1.0
                    rs, end = [], i
                    for e, j, s in ls:
                        if not e < s:
                            continue
                        r2 = E7.leg(e, j, s, h, l, c, atr, mg)
                        if r2 is not None:
                            rs.append(w * r2[0]); end = max(end, r2[1])
                    if not rs:
                        continue
                    nxt[key] = end + 1
                    same = np.where((mon == mon[i]) & (np.arange(n) < n - WIN - 1) & (np.arange(n) > 42))[0]
                    rb = None
                    if len(same):
                        q = int(same[rng.randrange(len(same))])
                        d = max((ls[-1][2] - ls[-1][0]) / ls[-1][0], RH.MIN_D)
                        rb = RS.manage(q, c[q], d, h, l, c, atr, mg, WIN)[0] * w * len(rs)
                    out.append((bn, arm, mg, sym, int(t4[i]), float(sum(rs)), rb))
    return out


def main():
    with Pool(max(2, os.cpu_count() - 1)) as pl:
        res = pl.map(run_sym, RH.symbols(), chunksize=4)
    rows = [x for r in res for x in r]
    rep = {}
    keys = sorted({(x[0], x[1], x[2]) for x in rows})
    for bn, arm, mg in keys:
        sel = [x for x in rows if (x[0], x[1], x[2]) == (bn, arm, mg)]
        a = E7.summ([x for x in sel if x[4] >= RH.SPLIT]); b = E7.summ([x for x in sel if x[4] < RH.SPLIT])
        rep[f"{bn}/{arm}/{mg}"] = {"25-26": a, "23-24": b}
        print(f"{bn:4s} {arm:10s} {mg:5s} | 25-26 n {a.get('n')} R {a.get('R')} lo {a.get('lo')} 승 {a.get('승')} edge {a.get('edge')} 합 {a.get('합R')} 낙폭 {a.get('낙폭')}"
              f" | 23-24 n {b.get('n')} R {b.get('R')} lo {b.get('lo')} 승 {b.get('승')} edge {b.get('edge')} 합 {b.get('합R')}", flush=True)
    json.dump(rep, open(os.path.join(RH.HERE, "zone_ab_short_2026_12_19.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
