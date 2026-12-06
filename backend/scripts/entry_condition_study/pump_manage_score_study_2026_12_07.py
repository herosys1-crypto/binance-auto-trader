"""급등 정점 4H(Fix 498·501) — 「반대 방향 심각도 점수」로 추가/청산 구간 나누기 (2026-12-07 사장님
「진입후 반대방향으로 가는 심각한 차트가 있는 경우 추가 포지션 진입가능 구간과 청산해야 할 구간을 만들어서 관리」). 연구 전용 · 주문 없음.
진입·재생·비용 = pump_manage_study_2026_12_07 과 같음. 점수는 1시간봉 마감마다, 그 시각에 이미 끝난 봉만 사용(미래 없음).
SHORT 기준(LONG 은 부호 반대) 점수 0~6:
  s1 마지막 마감 4H 종가 > 정점(신호 이후 최고가)      [LONG: < 돌파선(7일 고가)]
  s2 마지막 마감 4H 거래대금 ≥ 앞 20봉 평균 × 3 이고 반대 방향 봉(SHORT=양봉)
  s3 1H MACD 히스토 > 0 이고 3봉 연속 증가               [LONG: < 0 이고 3봉 연속 감소]
  s4 4H OBV 가 진입 뒤 최고(신고)                        [LONG: 진입 뒤 최저]
  s5 마지막 마감 일봉 종가 > 그 전날 고가                [LONG: < 전날 저가]
  s6 1H 종가 > 1H 볼밴(20,2) 상단                         [LONG: < 하단]
규칙: A 추가 = 불리 ≥ T% · 손절 전 · 점수 ≤ k → 1회 2배 / B 청산 = 점수 ≥ m · 불리 ≥ u% → 1H 종가 청산 /
      C = A+B, 점수 ≥ m 을 한 번이라도 보면 추가 금지 / D = 무조건 불리 10% 2배 추가(Fix 514) / 기준.
"""
import glob
import json
import os
import sys
from dataclasses import replace

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pump_add_study_2026_12_07 as A  # noqa: E402
import pump_manage_study_2026_12_07 as MS  # noqa: E402
from pump_add_study_2026_12_07 import PF, M, H  # noqa: E402

COST, UNIT = A.COST, A.UNIT
D = 24 * H


def aggv(rows, span):
    out, cur = [], None
    for t, o, h, l, c, v in rows:
        k = (t // (span * H)) * span * H
        if cur is None or cur[0] != k:
            if cur and cur[6] == span:
                out.append(cur)
            cur = [k, o, h, l, c, v, 1]
        else:
            cur[2] = max(cur[2], h); cur[3] = min(cur[3], l); cur[4] = c; cur[5] += v; cur[6] += 1
    if cur and cur[6] == span:
        out.append(cur)
    return out


def prep(rows):
    cl = [r[4] for r in rows]
    _, _, h1 = MS.macd(cl)
    up = [None] * len(rows); lo = [None] * len(rows)
    for i in range(19, len(rows)):
        w = cl[i - 19:i + 1]; mu = sum(w) / 20; sd = (sum((x - mu) ** 2 for x in w) / 20) ** .5
        up[i], lo[i] = mu + 2 * sd, mu - 2 * sd
    b4 = aggv(rows, 4)
    obv = [0.0] * len(b4)
    for i in range(1, len(b4)):
        obv[i] = obv[i - 1] + (b4[i][5] if b4[i][4] > b4[i - 1][4] else (-b4[i][5] if b4[i][4] < b4[i - 1][4] else 0))
    v3 = [False] * len(b4)
    for i in range(20, len(b4)):
        avg = sum(x[5] for x in b4[i - 20:i]) / 20
        v3[i] = avg > 0 and b4[i][5] >= 3 * avg
    dd = aggv(rows, 24)
    # 마감 시각 → 인덱스 (그 시각에 막 끝난 봉)
    e4 = {x[0] + 4 * H: i for i, x in enumerate(b4)}
    ed = {x[0] + D: i for i, x in enumerate(dd)}
    return {"h1": h1, "up": up, "lo": lo, "b4": b4, "obv": obv, "v3": v3, "dd": dd, "e4": e4, "ed": ed}


def manage(rows, j, en, P, rule, hold_ms, log=None):
    side, e, sl, tp = en["side"], en["e"], en["sl"], en["tp"]
    sg = 1 if side == "LONG" else -1
    pos = [[e, 1.0]]; fills = 1.0
    added = False; ban_add = False
    i4 = None; idd = None; obv_ext = None
    worst = 0.0
    for q in range(j, len(rows)):
        t, o, h, l, c, _ = rows[q]
        T = t + H
        avg = sum(a * b for a, b in pos) / sum(b for _, b in pos)
        worst = max(worst, (avg - (l if side == "LONG" else h)) / avg * sg * 100)
        ex = why = None
        if (side == "LONG" and l <= sl) or (side == "SHORT" and h >= sl):
            ex, why = (min(o, sl) if side == "LONG" else max(o, sl)), "SL"
        elif (side == "LONG" and h >= tp) or (side == "SHORT" and l <= tp):
            ex, why = tp, "TP"
        # 점수 (이 1H 마감 시각 기준)
        if T in P["e4"]:
            i4 = P["e4"][T]
            ob = P["obv"][i4]
            if obv_ext is None:
                obv_ext = ob
                s4_now = False
            else:
                s4_now = (ob > obv_ext) if side == "SHORT" else (ob < obv_ext)
                obv_ext = max(obv_ext, ob) if side == "SHORT" else min(obv_ext, ob)
            P["_s4"] = s4_now
        if T in P["ed"]:
            idd = P["ed"][T]
        s = 0
        if i4 is not None:
            b = P["b4"][i4]
            s += (b[4] > en["peak"]) if side == "SHORT" else (b[4] < en["brk"])
            s += P["v3"][i4] and ((b[4] > b[1]) if side == "SHORT" else (b[4] < b[1]))
            s += bool(P.get("_s4"))
        hs = P["h1"]
        if q >= 3:
            if side == "SHORT":
                s += hs[q] > 0 and hs[q] > hs[q - 1] > hs[q - 2] > hs[q - 3]
            else:
                s += hs[q] < 0 and hs[q] < hs[q - 1] < hs[q - 2] < hs[q - 3]
        if idd is not None and idd >= 1:
            dd = P["dd"]
            s += (dd[idd][4] > dd[idd - 1][2]) if side == "SHORT" else (dd[idd][4] < dd[idd - 1][3])
        if P["up"][q] is not None:
            s += (c > P["up"][q]) if side == "SHORT" else (c < P["lo"][q])
        adv = (e - c) / e * sg * 100
        if log is not None and ex is None:
            log.append((s, adv))
        if ex is None:
            if rule.get("B") and s >= rule["B"][0] and adv >= rule["B"][1]:
                ex, why = c, "B"
            elif t + H - en["T"] >= hold_ms:
                ex, why = c, "EXP"
        if ex is not None:
            tot = sum(b for _, b in pos)
            gross = sum(b * UNIT * (ex - a) / a * sg for a, b in pos)
            return {"pnl": gross - (fills + tot) * UNIT * COST, "why": why, "out": T, "added": added, "worst": worst}
        if rule.get("C") and s >= rule["B"][0]:
            ban_add = True
        if not added and not ban_add:
            beyond = (c <= sl) if side == "LONG" else (c >= sl)
            fire = False
            if rule.get("A"):
                Tt, k, mult = rule["A"]
                fire = adv >= Tt and s <= k
            elif rule.get("D"):
                fire = adv >= 10
            if fire and not beyond:
                mult = rule["A"][2] if rule.get("A") else rule["D"]
                pos.append([c, float(mult)]); fills += mult; added = True
    return None


def build_rules():
    R = {"기준": {}, "D 무조건+10% x2": {"D": 2}}
    for T in (8, 10, 12):
        for k in (1, 2):
            R[f"A T{T} k≤{k}"] = {"A": (T, k, 2)}
    for m in (3, 4, 5):
        for u in (0, 5):
            R[f"B m≥{m} u{u}"] = {"B": (m, u)}
    for T in (8, 10, 12):
        for k in (1, 2):
            for m in (3, 4, 5):
                for u in (0, 5):
                    R[f"C T{T} k≤{k} m≥{m} u{u}"] = {"A": (T, k, 2), "B": (m, u), "C": 1}
    for m in (3, 4, 5):          # 무조건 추가 + 청산 구간
        R[f"D+B m≥{m} u0"] = {"D": 2, "B": (m, 0)}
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
    R = build_rules()
    out = {"t0": t0, "t1": t1, "sets": {}, "score_dist": {}}
    for setname, kw in (("운영 4H", {}), ("4hx 완화", A.RELAX[3][1])):
        p = replace(PF.Params(), **kw)
        ens = []
        for s, b in bars.items():
            sig = [PF.is_peak_signal(b, i, p) for i in range(len(b))]
            ens += MS.entries_x(s, b, sig, p)
        PP = {}
        res = {}
        dist = {}
        for side in ("SHORT", "LONG"):
            sub = [x for x in ens if x["side"] == side]
            # 점수 분포: 기준 경로에서 「불리(종가 기준 adv>0) 상태로 점수 ≥ s 를 처음 본 거래」의 끝 결과
            rows_d = {sc: {"n": 0, "SL": 0, "TP": 0, "EXP": 0, "pnl": 0.0} for sc in range(7)}
            for rn, rule in R.items():
                tr = []
                for en in sub:
                    sy = en["sym"]
                    if sy not in PP:
                        PP[sy] = prep(data[sy])
                    j = idx[sy].get(en["T"])
                    if j is None:
                        continue
                    P = dict(PP[sy]); P["_s4"] = False
                    log = [] if rn == "기준" else None
                    r = manage(data[sy], j, en, P, rule, p.hold_ms, log)
                    if r:
                        tr.append({**r, "T": en["T"], "sym": sy})
                        if log is not None:
                            mx = max([sc for sc, adv in log if adv > 0], default=-1)
                            for sc in range(0, mx + 1):
                                d_ = rows_d[sc]; d_["n"] += 1; d_[r["why"]] = d_.get(r["why"], 0) + 1; d_["pnl"] += r["pnl"]
                res[f"{side}|{rn}"] = MS.stats(tr, mid)
            for sc, d_ in rows_d.items():
                if d_["n"]:
                    d_["손절%"] = round(100 * d_["SL"] / d_["n"], 1); d_["건당"] = round(d_["pnl"] / d_["n"], 1)
            dist[side] = rows_d
        out["sets"][setname] = res
        out["score_dist"][setname] = dist
        for side in ("SHORT", "LONG"):
            b0 = res[f"{side}|기준"]; d0 = res[f"{side}|D 무조건+10% x2"]
            print(f"\n## {setname} {side} 기준 n{b0['n']} 합{b0['합계']:+.0f} 앞{b0['앞']:+.0f} 뒤{b0['뒤']:+.0f} | D 합{d0['합계']:+.0f} 앞{d0['앞']:+.0f} 뒤{d0['뒤']:+.0f}", flush=True)
            print("  점수 분포(불리 중 점수≥s 를 본 거래):", {sc: (v["n"], v.get("손절%"), v.get("건당")) for sc, v in dist[side].items()}, flush=True)
            for rn in R:
                v = res[f"{side}|{rn}"]
                if not v.get("n"):
                    continue
                star = "★" if v["앞"] > max(b0["앞"], d0["앞"]) and v["뒤"] > max(b0["뒤"], d0["뒤"]) else ("☆" if v["앞"] > b0["앞"] and v["뒤"] > b0["뒤"] else " ")
                print(f" {star} {rn:22s} n{v['n']:3d} 합{v['합계']:+7.0f} 승{v['승률']:5.1f} 최악{v['최악']:+5.0f} 낙폭{v['최대낙폭']:+5.0f} 앞{v['앞']:+5.0f} 뒤{v['뒤']:+5.0f} {v['청산사유']}", flush=True)
    json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "pump_manage_score_study_2026_12_07.json"), "w", encoding="utf-8"),
              ensure_ascii=False)


if __name__ == "__main__":
    main()
