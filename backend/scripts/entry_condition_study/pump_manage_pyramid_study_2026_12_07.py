"""급등 정점 4H(Fix 498·501) — 유리한 방향 추가(피라미딩) 검증 (2026-12-07 사장님 「수익이 확실하면 추가 포지션 진입도 고려한 관리로직이야」).
연구 전용 · 주문 없음. 진입·재생·비용·점수 = pump_manage_score_study_2026_12_07 과 같음.
  P1 x/m      : 1H 종가 유리 x% 도달 → m 배 한 번 추가 · 손절·익절 원래대로
  P2 x/m      : P1 + 추가 순간 손절을 진입가(본전)로
  P3 x/m      : P1 + 확인 조건(1H MACD 히스토가 유리 방향 · 반대 심각도 점수 0 · 마지막 4H 거래대금 ≤ 앞 20봉 평균)
  P3b x/m     : P3 + 본전 손절
  +D          : Fix 514 (1H 종가 불리 10% → 2배 한 번 추가) 와 함께 — 최대 추가 2회(유리 1·불리 1)
"""
import glob
import json
import os
import sys
from dataclasses import replace

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pump_add_study_2026_12_07 as A  # noqa: E402
import pump_manage_study_2026_12_07 as MS  # noqa: E402
import pump_manage_score_study_2026_12_07 as SC  # noqa: E402
from pump_add_study_2026_12_07 import PF, M, H  # noqa: E402

COST, UNIT = A.COST, A.UNIT


def vol_low(P, i4):
    b4 = P["b4"]
    if i4 is None or i4 < 20:
        return False
    avg = sum(x[5] for x in b4[i4 - 20:i4]) / 20
    return b4[i4][5] <= avg


def manage(rows, j, en, P, rule, hold_ms):
    side, e, sl, tp = en["side"], en["e"], en["sl"], en["tp"]
    sg = 1 if side == "LONG" else -1
    pos = [[e, 1.0]]; fills = 1.0
    fav_added = adv_added = False
    i4 = idd = obv_ext = None
    s4 = False
    worst = 0.0
    for q in range(j, len(rows)):
        t, o, h, l, c, _ = rows[q]
        T = t + H
        ex = why = None
        if (side == "LONG" and l <= sl) or (side == "SHORT" and h >= sl):
            ex, why = (min(o, sl) if side == "LONG" else max(o, sl)), ("BE" if sl == e else "SL")
        elif (side == "LONG" and h >= tp) or (side == "SHORT" and l <= tp):
            ex, why = tp, "TP"
        avg = sum(a * b for a, b in pos) / sum(b for _, b in pos)
        worst = max(worst, (avg - (l if side == "LONG" else h)) / avg * sg * 100)
        if T in P["e4"]:
            i4 = P["e4"][T]
            ob = P["obv"][i4]
            if obv_ext is None:
                obv_ext = ob; s4 = False
            else:
                s4 = (ob > obv_ext) if side == "SHORT" else (ob < obv_ext)
                obv_ext = max(obv_ext, ob) if side == "SHORT" else min(obv_ext, ob)
        if T in P["ed"]:
            idd = P["ed"][T]
        if ex is None and T - en["T"] >= hold_ms:
            ex, why = c, "EXP"
        if ex is not None:
            tot = sum(b for _, b in pos)
            gross = sum(b * UNIT * (ex - a) / a * sg for a, b in pos)
            return {"pnl": gross - (fills + tot) * UNIT * COST, "why": why, "out": T, "worst": worst,
                    "fav": fav_added, "adv": adv_added, "units": tot}
        # 점수
        s = 0
        if i4 is not None:
            b = P["b4"][i4]
            s += (b[4] > en["peak"]) if side == "SHORT" else (b[4] < en["brk"])
            s += P["v3"][i4] and ((b[4] > b[1]) if side == "SHORT" else (b[4] < b[1]))
            s += s4
        hs = P["h1"]
        if q >= 3:
            s += (hs[q] > 0 and hs[q] > hs[q - 1] > hs[q - 2] > hs[q - 3]) if side == "SHORT" else (hs[q] < 0 and hs[q] < hs[q - 1] < hs[q - 2] < hs[q - 3])
        if idd is not None and idd >= 1:
            dd = P["dd"]
            s += (dd[idd][4] > dd[idd - 1][2]) if side == "SHORT" else (dd[idd][4] < dd[idd - 1][3])
        if P["up"][q] is not None:
            s += (c > P["up"][q]) if side == "SHORT" else (c < P["lo"][q])
        fav = (c - e) / e * sg * 100
        beyond = (c <= sl) if side == "LONG" else (c >= sl)
        # 유리 추가
        if rule.get("P") and not fav_added and fav >= rule["P"][0] and not beyond:
            ok = True
            if rule.get("confirm"):
                macd_ok = (hs[q] < 0) if side == "SHORT" else (hs[q] > 0)
                ok = macd_ok and s == 0 and vol_low(P, i4)
            # 추가가가 이미 익절선 너머면 의미 없음
            if (side == "SHORT" and c <= tp) or (side == "LONG" and c >= tp):
                ok = False
            if ok:
                pos.append([c, float(rule["P"][1])]); fills += rule["P"][1]; fav_added = True
                if rule.get("be"):
                    sl = min(sl, e) if side == "SHORT" else max(sl, e)
        # 불리 추가(Fix 514)
        if rule.get("D") and not adv_added and -fav >= 10 and not beyond:
            pos.append([c, 2.0]); fills += 2.0; adv_added = True
    return None


def build():
    R = {"기준": {}, "D Fix514": {"D": 1}}
    for x in (3, 5, 8):
        for m in (0.5, 1.0):
            R[f"P1 {x}%/{m}"] = {"P": (x, m)}
            R[f"P2 {x}%/{m}"] = {"P": (x, m), "be": 1}
            R[f"P3 {x}%/{m}"] = {"P": (x, m), "confirm": 1}
            R[f"P3b {x}%/{m}"] = {"P": (x, m), "confirm": 1, "be": 1}
            R[f"P1 {x}%/{m}+D"] = {"P": (x, m), "D": 1}
            R[f"P2 {x}%/{m}+D"] = {"P": (x, m), "be": 1, "D": 1}
            R[f"P3 {x}%/{m}+D"] = {"P": (x, m), "confirm": 1, "D": 1}
    return R


def main():
    data = {}
    for f in sorted(glob.glob(os.path.join(M.D, "*.json"))):
        rows = json.load(open(f))
        if len(rows) >= 240:
            data[os.path.basename(f)[:-5]] = rows
    t0 = min(r[0][0] for r in data.values()); t1 = max(r[-1][0] for r in data.values()) + H
    mid = (t0 + t1) / 2
    bars = {s: PF.indicators(M.agg(rows, 4, 0)) for s, rows in data.items()}
    idx = {s: {r[0]: k for k, r in enumerate(rows)} for s, rows in data.items()}
    R = build()
    out = {"t0": t0, "t1": t1, "sets": {}}
    PP = {}
    for setname, kw in (("운영 4H", {}), ("4hx 완화", A.RELAX[3][1])):
        p = replace(PF.Params(), **kw)
        ens = []
        for s, b in bars.items():
            sig = [PF.is_peak_signal(b, i, p) for i in range(len(b))]
            ens += MS.entries_x(s, b, sig, p)
        res = {}
        for side in ("SHORT", "LONG"):
            sub = [x for x in ens if x["side"] == side]
            for rn, rule in R.items():
                tr = []
                for en in sub:
                    sy = en["sym"]
                    if sy not in PP:
                        PP[sy] = SC.prep(data[sy])
                    j = idx[sy].get(en["T"])
                    if j is None:
                        continue
                    r = manage(data[sy], j, en, PP[sy], rule, p.hold_ms)
                    if r:
                        tr.append({**r, "T": en["T"], "sym": sy})
                st = MS.stats(tr, mid)
                st["유리추가"] = sum(x["fav"] for x in tr); st["불리추가"] = sum(x["adv"] for x in tr)
                res[f"{side}|{rn}"] = st
        out["sets"][setname] = res
        for side in ("SHORT", "LONG"):
            b0 = res[f"{side}|기준"]; d0 = res[f"{side}|D Fix514"]
            print(f"\n## {setname} {side} 기준 n{b0['n']} 합{b0['합계']:+.0f} 앞{b0['앞']:+.0f} 뒤{b0['뒤']:+.0f} 낙폭{b0['최대낙폭']:+.0f} | Fix514 합{d0['합계']:+.0f} 앞{d0['앞']:+.0f} 뒤{d0['뒤']:+.0f} 낙폭{d0['최대낙폭']:+.0f}", flush=True)
            for rn in R:
                v = res[f"{side}|{rn}"]
                if not v.get("n"):
                    continue
                ref = d0 if rn.endswith("+D") else b0
                star = "★" if v["앞"] > max(b0["앞"], d0["앞"]) and v["뒤"] > max(b0["뒤"], d0["뒤"]) else ("☆" if v["앞"] > ref["앞"] and v["뒤"] > ref["뒤"] else " ")
                print(f" {star} {rn:16s} n{v['n']:3d} 합{v['합계']:+7.0f} 승{v['승률']:5.1f} 최악{v['최악']:+5.0f} 낙폭{v['최대낙폭']:+5.0f} 앞{v['앞']:+5.0f} 뒤{v['뒤']:+5.0f} 유리{v['유리추가']} 불리{v['불리추가']} {v['청산사유']}", flush=True)
    json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "pump_manage_pyramid_study_2026_12_07.json"), "w", encoding="utf-8"),
              ensure_ascii=False)


if __name__ == "__main__":
    main()
