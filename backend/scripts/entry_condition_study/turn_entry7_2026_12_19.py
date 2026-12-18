"""꺾임 SHORT — 「먼저 진입」 vs 「최소 7% 반등 뒤 진입」 (2026-12-19 사장님 「최소한 7% 후 또는 먼저 진입하는 로직이 필요해」).
#4698(CLO)은 확인을 36시간 기다려 바닥 0.04251 에 SHORT → 곧바로 +7% 반등. 진입 방식만 바꿔 같은 신호로 비교한다.
  E0   신호 봉 종가 즉시 (먼저)
  E7   신호 봉 종가 × 1.07 지정가 · 10일 안에 닿으면 체결 · 안 닿으면 거래 없음 (늦으면 쫓지 않고 반등을 기다림)
  E0+7 절반 E0 · 절반 E7 (E7 안 닿으면 절반만)
  L7   「늦은 기준가」 = 신호 뒤 처음으로 종가가 신호 종가 −20% 아래로 마감한 봉 (확인 진입이 바닥에서 들어가던 자리) × 1.07 지정가
       — #4698 같은 경우 재현용. 기준 봉에서 바로 들어가는 L0 과 비교.
손절 = 신호 시점 min(7일 고점 × 1.02, 신호 종가 × 1.25) 가격 그대로(진입가가 바뀌어도 손절 가격은 같음) · 진입가 ≥ 손절이면 거래 없음.
관리 = FIX25(2.5R) · BT5 · STEP (retry_short_1_vsh.manage) · R 은 각 진입의 손절폭 기준 · 1회만.
신호 = 1번 · T전체1.5 · T핵심1.5 (turn_peak_short_2026_12_19). 연구 전용 — 주문 없음. 7%·20%·10일 = 사장님 7% 외 Claude가 정함.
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
from app.services import pump_flip as PF  # noqa: E402

P = PF.Params()
SIGS = ("1번", "T전체1.5", "T핵심1.5")
MODES = ("E0", "E7", "E0+7", "L0", "L7")
MGS = ("FIX25", "BT5", "STEP")
WIN = 60          # 10일(4시간봉)
BUMP, LATE = 0.07, 0.20


def fill_after(h, k0, px, n):
    for j in range(k0, min(k0 + WIN, n - 2)):
        if h[j] >= px:
            return j
    return None


def leg(e, j, sl, h, l, c, atr, mg):
    """j 봉에서 e 에 체결된 SHORT 한 다리 → (R, 끝 봉). 체결 봉 안에서 손절가에 닿았으면 손절(보수적)."""
    d = (sl - e) / e
    if d <= 0:
        return None
    d = max(d, RH.MIN_D)
    if e != c[j] and h[j] >= e * (1 + d):         # 지정가(종가 아닌) 체결 봉 고가가 손절까지 = 오르며 체결→손절 순서 · 종가 진입(E0·L0)은 봉 마감 뒤라 해당 없음
        return -1 - RH.FEE / d, j
    return RS.manage(j, e, d, h, l, c, atr, mg, WIN)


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
    for sg in SIGS:
        nxt = {(m, mg): 0 for m in MODES for mg in MGS}
        for i in range(42, n - 2):
            if not (q24[i] >= RH.LIQ):
                continue
            ok = PF.is_peak_signal(b4, i, P) if sg == "1번" else TP.turn(b4, i, ex, 1.5, sg == "T전체1.5")
            if not ok:
                continue
            hi7 = h[i - 42:i + 1].max()
            sl = min(hi7 * (1 + P.short_peak_buf), c[i] * (1 + P.short_max_sl))
            late = next((k for k in range(i + 1, min(i + WIN, n - 2)) if c[k] <= c[i] * (1 - LATE)), None)
            for mg in MGS:
                legs = {}
                legs["E0"] = [(c[i], i)]
                j7 = fill_after(h, i + 1, c[i] * (1 + BUMP), n)
                legs["E7"] = [(c[i] * (1 + BUMP), j7)] if j7 is not None else []
                legs["E0+7"] = [(c[i], i)] + legs["E7"]
                if late is not None:
                    legs["L0"] = [(c[late], late)]
                    jl = fill_after(h, late + 1, c[late] * (1 + BUMP), n)
                    legs["L7"] = [(c[late] * (1 + BUMP), jl)] if jl is not None else []
                for m, ls in legs.items():
                    if not ls or i < nxt[(m, mg)]:
                        continue
                    w = 0.5 if m == "E0+7" else 1.0
                    rs, end = [], i
                    for e, j in ls:
                        z2 = leg(e, j, sl, h, l, c, atr, mg)
                        if z2 is not None:
                            rs.append(w * z2[0]); end = max(end, z2[1])
                    if not rs:
                        continue
                    nxt[(m, mg)] = end + 1
                    same = np.where((mon == mon[i]) & (np.arange(n) < n - WIN - 1) & (np.arange(n) > 42))[0]
                    rb = []
                    if len(same):
                        q = int(same[rng.randrange(len(same))])
                        d = max((sl - c[i]) / c[i], RH.MIN_D)
                        rb = [RS.manage(q, c[q], d, h, l, c, atr, mg, WIN)[0] * (w * len(rs))]
                    out.append((sg, m, mg, sym, int(t4[i]), float(sum(rs)), rb[0] if rb else None))
    return out


def summ(rows):
    if not rows:
        return {"n": 0}
    r = np.array([x[5] for x in rows]); rb = np.array([x[6] for x in rows if x[6] is not None])
    se = r.std(ddof=1) / np.sqrt(len(r)) if len(r) > 1 else 0
    eq = np.cumsum(r[np.argsort([x[4] for x in rows])])
    return {"n": len(r), "R": round(float(r.mean()), 3), "lo": round(float(r.mean() - 1.645 * se), 3),
            "승": round(float((r > 0).mean()), 3), "edge": round(float(r.mean() - rb.mean()), 3) if len(rb) else None,
            "합R": round(float(r.sum()), 1), "낙폭": round(float((eq - np.maximum.accumulate(np.r_[0, eq])[1:]).min()), 1)}


def main():
    with Pool(max(2, os.cpu_count() - 1)) as pl:
        res = pl.map(run_sym, RH.symbols(), chunksize=4)
    rows = [x for r in res for x in r]
    rep = {}
    for sg in SIGS:
        for mg in MGS:
            for m in MODES:
                sel = [x for x in rows if x[0] == sg and x[1] == m and x[2] == mg]
                a = summ([x for x in sel if x[4] >= RH.SPLIT]); b = summ([x for x in sel if x[4] < RH.SPLIT])
                rep[f"{sg}/{mg}/{m}"] = {"25-26": a, "23-24": b}
                print(f"{sg:8s} {mg:5s} {m:5s} | 25-26 n {a.get('n')} R {a.get('R')} lo {a.get('lo')} 승 {a.get('승')} edge {a.get('edge')} 합 {a.get('합R')} 낙폭 {a.get('낙폭')}"
                      f" | 23-24 n {b.get('n')} R {b.get('R')} lo {b.get('lo')} 승 {b.get('승')} edge {b.get('edge')} 합 {b.get('합R')}", flush=True)
    json.dump(rep, open(os.path.join(RH.HERE, "turn_entry7_2026_12_19.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
