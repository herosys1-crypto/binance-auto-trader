"""급등 정점 가족 — 「진입 뒤 **빠른 신호**(1시간봉)로 반대 전환 + 손실이면 청산」 과거 재생
(2026-12-08 사장님 「빠른 신호로 재생도 진행해줘」 — 앞 재생 pump_reversal_exit_study(느린 추세 5칸)는 기각 D-176). 연구 전용 · 주문 없음.

바탕 = 실제 엔진 청산(engine: TP 남은 25%씩 · TP1 뒤 5%p 트레일링 · 강제 손절). 빠른 청산은 TP1 **전**에만, 진입 뒤 2번째 1시간봉부터,
그 봉 종가에서 ROI(레버 2) ≤ −X 이고 아래 신호가 켜지면 종가에 전량 청산. 「불리 방향」 = SHORT 위 / LONG 아래.
  · peak  : (SHORT 만) 종가가 급등 고점(peak) 을 넘음 = 정점 가설 깨짐
  · hh    : 종가가 진입 뒤 최고가(SHORT)/최저가(LONG) 를 넘어섬 = 진입 뒤 새 극값 돌파
  · ema3/ema6 : 1시간 EMA20 의 불리 쪽에서 연속 3/6봉 마감
  · vol   : 거래량 ≥ 직전 20봉 평균 × 3 이고 불리 방향 몸통 ≥ 2%
  · stair : 불리 방향 종가 3연속 + 저가(SHORT)/고가(LONG) 2연속 같은 방향 (계단 구조 전환)
X = 0(손실이면) / 10 / 20. 같은 1시간봉 손절·익절 = 손절 먼저. 앞·뒤 절반 모두 나아진 것만 후보.
출력 화면 + pump_fast_exit_study_2026_12_08.json
"""
import glob
import json
import os
import sys
from dataclasses import replace

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pump_add_study_2026_12_07 as A  # noqa: E402
import pump_relax_filter_study_2026_12_07 as R  # noqa: E402
import pump_4hx_live_study_2026_12_08 as X4  # noqa: E402
import trend_barrier_prob as TB  # noqa: E402
from pump_add_study_2026_12_07 import PF, M, H  # noqa: E402


def feats(rows):
    a = np.array([r[:6] for r in rows], dtype=float)
    c, v = a[:, 4], a[:, 5]
    e20 = TB.ema(c, 20)
    va = np.full(len(a), np.nan)
    cs = np.concatenate([[0.0], np.cumsum(v)])
    for i in range(20, len(a)):
        va[i] = (cs[i] - cs[i - 20]) / 20
    return {"o": a[:, 1], "h": a[:, 2], "l": a[:, 3], "c": c, "v": v, "e20": e20, "va": va}


def signal(rule, F, en, j, q, side):
    s = 1 if side == "SHORT" else -1                        # 불리 방향 부호 (SHORT 는 위가 불리)
    o, h, l, c = F["o"], F["h"], F["l"], F["c"]
    m = rule["sig"]
    if m == "peak":
        return side == "SHORT" and c[q] > en["peak"]
    if m == "hh":
        if q - j < 2:
            return False
        ext = h[j:q].max() if side == "SHORT" else l[j:q].min()
        return (c[q] - ext) * s > 0
    if m.startswith("ema"):
        k = int(m[3:])
        if q - k + 1 < j:
            return False
        return all((c[i] - F["e20"][i]) * s > 0 for i in range(q - k + 1, q + 1))
    if m == "vol":
        return (not np.isnan(F["va"][q]) and F["v"][q] >= 3 * F["va"][q] and (c[q] - o[q]) / o[q] * s >= 0.02)
    if m == "stair":
        if q - 3 < j - 1:
            return False
        return ((c[q] - c[q - 1]) * s > 0 and (c[q - 1] - c[q - 2]) * s > 0 and (c[q - 2] - c[q - 3]) * s > 0
                and ((l[q] - l[q - 1]) > 0 and (l[q - 1] - l[q - 2]) > 0 if side == "SHORT"
                     else (h[q] - h[q - 1]) < 0 and (h[q - 1] - h[q - 2]) < 0))
    return False


def path(rows, F, idx, en, rule):
    side, e = en["side"], en["e"]
    sgn = 1 if side == "LONG" else -1
    s_l = en["sl"]
    j = idx.get(en["T"])
    if j is None:
        return None
    rem, real, k, peak = 1.0, 0.0, 0, None
    tps = [e * (1 + sgn * m) for m in X4.ENGINE_TPS]
    roi = lambda px: (px - e) / e * sgn * 100 * 2

    def close_all(px, why, t):
        nonlocal real
        real += rem * A.UNIT * ((px - e) / e * sgn) - rem * A.UNIT * A.COST
        return {"pnl": real - A.UNIT * A.COST, "why": why, "out": t + H, "tp_n": k}

    for q in range(j, len(rows)):
        t, o, h, l, c, _ = rows[q]
        adv, fav = (l, h) if side == "LONG" else (h, l)
        if (l <= s_l) if side == "LONG" else (h >= s_l):
            return close_all(min(o, s_l) if side == "LONG" else max(o, s_l), "SL" if k == 0 else f"SL+TP{k}", t)
        if k >= 1 and roi(adv) <= peak - 5.0:
            px = e * (1 + sgn * (peak - 5.0) / 200)
            px = min(px, o) if side == "LONG" else max(px, o)
            return close_all(px, f"TRAIL+TP{k}", t)
        while k < len(tps) and ((fav >= tps[k]) if side == "LONG" else (fav <= tps[k])):
            part = rem * 0.25
            real += part * A.UNIT * ((tps[k] - e) / e * sgn) - part * A.UNIT * A.COST
            rem -= part; k += 1
        if k >= 1:
            peak = max(peak if peak is not None else -1e9, roi(fav))
            if roi(c) <= peak - 5.0:
                return close_all(c, f"TRAIL+TP{k}", t)
        elif rule is not None and q >= j + 1 and roi(c) <= -rule["X"] and signal(rule, F, en, j, q, side):
            return close_all(c, "FAST", t)
    c = rows[-1][4]
    real += rem * A.UNIT * ((c - e) / e * sgn)
    return {"pnl": real - A.UNIT * A.COST - rem * A.UNIT * A.COST, "why": "OPEN", "out": rows[-1][0] + H, "tp_n": k}


RULES = [None] + [{"sig": s, "X": x} for s in ("peak", "hh", "ema3", "ema6", "vol", "stair") for x in (0, 10, 20)]
rname = lambda r: "바탕(엔진)" if r is None else f"{r['sig']}_X{r['X']}"


def main():
    data = {}
    for f in sorted(glob.glob(os.path.join(M.D, "*.json"))):
        rows = json.load(open(f))
        if len(rows) >= 240:
            data[os.path.basename(f)[:-5]] = rows
    t0 = min(r[0][0] for r in data.values()); t1 = max(r[-1][0] for r in data.values()) + H
    mid = (t0 + t1) / 2
    br = data["BTCUSDT"]; bi = {r[0]: k for k, r in enumerate(br)}

    def btc(T, hours):
        i, j = bi.get(T - H), bi.get(T - H - hours * H)
        return None if i is None or j is None else round((br[i][4] / br[j][4] - 1) * 100, 2)

    def agg_v(rows):
        b = M.agg(rows, 4, 0)
        vol = {}
        for r in rows:
            kk = (r[0] // H // 4) * 4 * H
            vol[kk] = vol.get(kk, 0) + r[5]
        for x in b:
            x["v"] = vol.get(x["t"], 0)
        return PF.indicators(b)

    ens = {}
    for name, kw in (("4H", {}), ("4hx", R.RELAX_KW)):
        p = replace(PF.Params(), **kw)
        out = []
        for s, rows in data.items():
            b = agg_v(rows)
            sig = [PF.is_peak_signal(b, i, p) for i in range(len(b))]
            out += R.entries_f(s, b, sig, p, btc)
        ens[name] = out
    used = {en["sym"] for lst in ens.values() for en in lst}
    idx = {s: {r[0]: k for k, r in enumerate(data[s])} for s in used}
    FF = {s: feats(data[s]) for s in used}
    res = {"t0": t0, "t1": t1, "symbols": len(data), "n_entries": {k: len(v) for k, v in ens.items()}, "rules": {}}
    base = {}
    for rule in RULES:
        out = {}
        for fam, lst in ens.items():
            trs = []
            for en in lst:
                r = path(data[en["sym"]], FF[en["sym"]], idx[en["sym"]], en, rule)
                if r:
                    trs.append({**en, **r})
            if rule is None:
                base[fam] = {(x["sym"], x["T"], x["side"]): x for x in trs}
            for side in ("SHORT", "LONG", "ALL"):
                sub = [x for x in trs if side == "ALL" or x["side"] == side]
                s = X4.st(sub, mid)
                fx = [x for x in sub if x["why"] == "FAST"]
                b0 = [base[fam][(x["sym"], x["T"], x["side"])] for x in fx]
                s["빠른청산"] = len(fx)
                s["그대로였다면"] = {"손절": sum(y["why"] == "SL" for y in b0), "TP1이상": sum(y["tp_n"] >= 1 for y in b0),
                                "열림": sum(y["why"] == "OPEN" for y in b0),
                                "손익차": round(sum(x["pnl"] for x in fx) - sum(y["pnl"] for y in b0), 1)}
                out[f"{fam}|{side}"] = s
        res["rules"][rname(rule)] = out

    b = res["rules"]["바탕(엔진)"]
    print(f"종목 {len(data)} · 진입 {res['n_entries']}")
    for key in ("4H|SHORT", "4H|LONG", "4hx|SHORT", "4hx|LONG"):
        v0 = b[key]
        if not v0["n"]:
            continue
        print(f"\n## {key}  바탕 n{v0['n']} 합{v0['합계']:+.1f} 승{v0['승률']} 최악{v0['최악']:+.1f} 낙폭{v0['낙폭']:+.1f} 앞{v0['앞']:+.1f} 뒤{v0['뒤']:+.1f} 손절{v0['손절']}")
        rows_ = []
        for nm, o in res["rules"].items():
            if nm == "바탕(엔진)" or not o[key]["빠른청산"]:
                continue
            v = o[key]
            rows_.append((v["합계"] - v0["합계"], nm, v, v["앞"] - v0["앞"], v["뒤"] - v0["뒤"]))
        for d, nm, v, da, db in sorted(rows_, key=lambda z: -z[0]):
            g = v["그대로였다면"]
            print(f" {'◎' if da > 0 and db > 0 else ' '} {nm:10s} Δ{d:+8.1f} (앞{da:+7.1f} 뒤{db:+7.1f}) 최악{v['최악']:+6.1f} 낙폭{v['낙폭']:+7.1f} "
                  f"청산{v['빠른청산']:3d} → 그대로면 손절{g['손절']} TP1+{g['TP1이상']} 열림{g['열림']}")
    json.dump(res, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "pump_fast_exit_study_2026_12_08.json"), "w",
                        encoding="utf-8"), ensure_ascii=False, default=str)


if __name__ == "__main__":
    main()
