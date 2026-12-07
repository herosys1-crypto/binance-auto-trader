"""급등 정점 가족(4H 실주문 · 4hx) — 「진입 뒤 추세가 반대로 바뀌고 손실 중이면 청산」 과거 재생
(2026-12-08 사장님 「포지션 진입후에도 실시간 차트분석으로 … 다른 방향으로 전환되어 손실이 방향으로 진행되면 관리가 가능한건지?」
 → 「과거 데이터 재생부터 진행해줘」). 연구 전용 · 주문 없음 · 판정 무변경.

바탕 = 실제 엔진 청산(pump_4hx_live_study.engine_path: TP 25%씩 · TP1 뒤 트레일링 5%p · 강제 손절 끝까지).
여기에 TP1 **전**에만 도는 「반전 청산」을 더한다 — 1시간봉 마감마다:
  추세 5칸(trend_barrier_prob.states: 4H EMA20·50 · 일봉 EMA20·50 · 7일 변화) 중 포지션에 불리한 칸 수 adv,
  ROI(레버 2) ≤ −X 이고 진입 뒤 min_hold 시간 지났고, 아래 방식 조건이 맞으면 그 봉 종가에 전량 청산.
  · level : adv ≥ N
  · worsen: adv ≥ N 이고 adv > 진입 때 adv (진입 때보다 나빠짐)
  · flip  : 진입 뒤 한 번이라도 adv ≤ N−2 (우리 쪽으로 갔다가) 다시 adv ≥ N (되돌아 반대로 전환)
  · loss  : 추세 무시 손실만 (비교용 — 「추세 판단이 손실 컷보다 나은가」)
여러 변형을 돌리므로 앞·뒤 절반 모두 나아진 것만 후보로 본다(과적합 경계). 같은 1시간봉 손절·익절 = 손절 먼저.
출력 화면 + pump_reversal_exit_study_2026_12_08.json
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


def adv_count(st_row, side):
    """불리한 칸 수 (SHORT = 가격이 EMA 위·7일 상승인 칸, LONG = 반대). 계산 불가 = None."""
    if st_row[0] < 0:
        return None
    up = int(st_row.sum())
    return up if side == "SHORT" else 5 - up


def rev_path(rows, idx, en, stt, rule):
    """engine_path + TP1 전 반전 청산. rule = None(바탕) 또는 dict(mode, N, X, hold)."""
    side, e = en["side"], en["e"]
    sgn = 1 if side == "LONG" else -1
    s_l = en["sl"]
    j = idx.get(en["T"])
    if j is None:
        return None
    rem, real, k, peak = 1.0, 0.0, 0, None
    tps = [e * (1 + sgn * m) for m in X4.ENGINE_TPS]
    roi = lambda px: (px - e) / e * sgn * 100 * 2
    adv0 = adv_count(stt[j - 1], side) if j >= 1 else None
    went_ok = False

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
        elif rule is not None:                                   # TP1 전에만 반전 청산
            a = adv_count(stt[q], side)
            if a is not None and a <= rule["N"] - 2:
                went_ok = True
            if t + H - en["T"] >= rule["hold"] * H and roi(c) <= -rule["X"] and a is not None:
                m = rule["mode"]
                hit = (m == "loss" or (m == "level" and a >= rule["N"])
                       or (m == "worsen" and a >= rule["N"] and adv0 is not None and a > adv0)
                       or (m == "flip" and went_ok and a >= rule["N"]))
                if hit:
                    return close_all(c, "REV", t)
    c = rows[-1][4]
    real += rem * A.UNIT * ((c - e) / e * sgn)
    return {"pnl": real - A.UNIT * A.COST - rem * A.UNIT * A.COST, "why": "OPEN", "out": rows[-1][0] + H, "tp_n": k}


RULES = [None]
for mode in ("level", "worsen", "flip"):
    for N in (3, 4, 5):
        for Xl in (10, 20, 30):
            RULES.append({"mode": mode, "N": N, "X": Xl, "hold": 4})
for Xl in (10, 20, 30):
    RULES.append({"mode": "loss", "N": 0, "X": Xl, "hold": 4})


def rname(r):
    return "바탕(엔진)" if r is None else (f"{r['mode']}_X{r['X']}" if r["mode"] == "loss" else f"{r['mode']}_N{r['N']}_X{r['X']}")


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

    idx = {s: {r[0]: k for k, r in enumerate(rows)} for s, rows in data.items()}
    stt = {s: TB.states(np.array([r[4] for r in rows], dtype=float)) for s, rows in data.items()}
    ens = {}
    for name, kw in (("4H", {}), ("4hx", R.RELAX_KW)):
        p = replace(PF.Params(), **kw)
        out = []
        for s, rows in data.items():
            b = agg_v(rows)
            sig = [PF.is_peak_signal(b, i, p) for i in range(len(b))]
            out += R.entries_f(s, b, sig, p, btc)
        ens[name] = out
    res = {"t0": t0, "t1": t1, "symbols": len(data), "n_entries": {k: len(v) for k, v in ens.items()}, "rules": {}}

    # 진입 때 불리 칸 분포 (급등 정점 SHORT 는 대개 5칸 모두 불리로 시작)
    dist = {}
    for fam, lst in ens.items():
        for en in lst:
            j = idx[en["sym"]].get(en["T"])
            a = adv_count(stt[en["sym"]][j - 1], en["side"]) if j else None
            dist.setdefault(f"{fam}|{en['side']}", {}).setdefault(str(a), 0)
            dist[f"{fam}|{en['side']}"][str(a)] += 1
    res["entry_adv_dist"] = dist
    print("진입 때 불리 칸 수 분포:", json.dumps(dist, ensure_ascii=False))

    base = {}
    for rule in RULES:
        nm = rname(rule)
        out = {}
        for fam, lst in ens.items():
            trs = []
            for en in lst:
                r = rev_path(data[en["sym"]], idx[en["sym"]], en, stt[en["sym"]], rule)
                if r:
                    trs.append({**en, **r})
            if rule is None:
                base[fam] = {(x["sym"], x["T"], x["side"]): x for x in trs}
            for side in ("SHORT", "LONG", "ALL"):
                sub = [x for x in trs if side == "ALL" or x["side"] == side]
                s = X4.st(sub, mid)
                rev = [x for x in sub if x["why"] == "REV"]
                b0 = [base[fam][(x["sym"], x["T"], x["side"])] for x in rev]
                s["반전청산"] = len(rev)
                s["반전청산_그대로였다면"] = {"손절": sum(y["why"] == "SL" for y in b0), "TP1이상": sum(y["tp_n"] >= 1 for y in b0),
                                      "열림": sum(y["why"] == "OPEN" for y in b0),
                                      "손익차": round(sum(x["pnl"] for x in rev) - sum(y["pnl"] for y in b0), 1)}
                out[f"{fam}|{side}"] = s
        res["rules"][nm] = out

    b = res["rules"]["바탕(엔진)"]
    print(f"\n종목 {len(data)} · 진입 {res['n_entries']} · 앞/뒤 경계 = 기간 중간")
    for key in ("4H|SHORT", "4H|LONG", "4H|ALL", "4hx|SHORT", "4hx|LONG", "4hx|ALL"):
        v0 = b[key]
        if not v0["n"]:
            continue
        print(f"\n## {key}  바탕 n{v0['n']} 합{v0['합계']:+.1f} 승{v0['승률']} 최악{v0['최악']:+.1f} 낙폭{v0['낙폭']:+.1f} 앞{v0['앞']:+.1f} 뒤{v0['뒤']:+.1f} 손절{v0['손절']}")
        rows_ = []
        for nm, out in res["rules"].items():
            if nm == "바탕(엔진)":
                continue
            v = out[key]
            d, da, db = v["합계"] - v0["합계"], v["앞"] - v0["앞"], v["뒤"] - v0["뒤"]
            rows_.append((d, nm, v, da, db))
        rows_.sort(key=lambda z: -z[0])
        for d, nm, v, da, db in rows_:
            mark = "◎" if da > 0 and db > 0 else " "
            g = v["반전청산_그대로였다면"]
            print(f" {mark} {nm:18s} Δ{d:+8.1f} (앞{da:+7.1f} 뒤{db:+7.1f}) 합{v['합계']:+8.1f} 최악{v['최악']:+6.1f} 낙폭{v['낙폭']:+7.1f} "
                  f"반전청산{v['반전청산']:3d} → 그대로면 손절{g['손절']} TP1+{g['TP1이상']} 열림{g['열림']}")
    json.dump(res, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "pump_reversal_exit_study_2026_12_08.json"), "w",
                        encoding="utf-8"), ensure_ascii=False, default=str)


if __name__ == "__main__":
    main()
