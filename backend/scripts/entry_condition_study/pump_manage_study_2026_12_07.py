"""급등 정점 4H(Fix 498·501) — 진입 뒤 관리 규칙 비교 (2026-12-07 사장님 「포지션 진입후 관리가 가능하면 로직으로 만들고 싶어」).
연구 전용 · 주문 없음. 진입 = pump_add_study 의 상태기계(운영 4H 파라미터, long_max_dip 0.3) · 522종목 180일 1시간봉.
기준 = 고정 손절·익절·10일 기한. 1시간봉 안에서 손절과 익절이 같이 닿으면 손절 먼저(보수적).
규칙(모두 1시간봉 기준, 종가 판정은 그 봉 종가 체결):
  BE x      : 유리 x% 닿은 뒤 손절을 진입가로(다음 봉부터)
  PT y/tp   : 유리 y% 에서 절반 청산, 나머지 원래 익절
  PT y/tr z : 유리 y% 에서 절반, 나머지는 최유리가 대비 z% 되돌림(1H 종가) 청산
  TR z      : 유리 z% 간 뒤부터 최유리가 대비 z% 되돌림(1H 종가) 청산
  TRp z     : 진입부터 최유리가 대비 z% 되돌림 청산(무조건)
  MOM       : 4H 종가가 기준선 반대로 마감하면 청산 (SHORT = 정점(신호 이후 최고가) 위 · LONG = 돌파선(7일 고가) 아래)
  M1H       : 이익 중 1H MACD 가 반대로 교차하면 청산
  M4H       : 이익 중 4H MACD 히스토가 유리 방향에서 3봉 연속 줄면 4H 종가 청산
  TIME h/x  : h 시간 지나도 유리 x% 를 못 갔으면 청산
  ADD       : Fix 514 — 1H 종가가 진입가 대비 불리 10% → 2배 한 번 추가(손절 유지·익절 원래 값)
"""
import glob
import json
import os
import sys
from dataclasses import replace

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pump_add_study_2026_12_07 as A  # noqa: E402
from pump_add_study_2026_12_07 import PF, M, H  # noqa: E402

COST, UNIT = A.COST, A.UNIT


def ema(xs, k):
    a = 2 / (k + 1); e = None; out = []
    for x in xs:
        e = x if e is None else e + a * (x - e); out.append(e)
    return out


def macd(cl):
    m = [a - b for a, b in zip(ema(cl, 12), ema(cl, 26))]
    s = ema(m, 9)
    return m, s, [a - b for a, b in zip(m, s)]


def entries_x(sym, b, sig, p):
    """A.entries 와 같은 진입 + 관리용 기준선(정점·돌파선)."""
    ens = A.entries(sym, b, sig, p, False)
    tf = 4 * H
    bt = {x["t"] + tf: i for i, x in enumerate(b)}
    for en in ens:
        i = bt[en["T"]]
        # 신호 이후 최고가(정점) · 7일 고가(돌파선) 다시 계산
        j0 = i - en["f"]["bars"]
        en["peak"] = max(x["h"] for x in b[j0:i + 1])
        en["brk"] = max(x["h"] for x in b[j0 - 42:j0 + 1])
    return ens


def manage(rows, j, en, rule, m1, h4, hold_ms):
    side, e, sl, tp = en["side"], en["e"], en["sl"], en["tp"]
    sg = 1 if side == "LONG" else -1
    pos = [[e, 1.0]]          # [가격, 단위]
    realized = 0.0
    fills_u = 1.0             # 체결 단위 합(비용)
    best = e                  # 최유리가
    max_fav = 0.0
    be_on = False
    partial_done = False
    added = False
    tr_z = rule.get("tr")
    trp_z = rule.get("trp")
    worst = 0.0

    def close_all(px):
        nonlocal realized, fills_u
        u = sum(x[1] for x in pos)
        realized += sum(uu * UNIT * (px - pp) / pp * sg for pp, uu in pos)
        fills_u += u
        return realized - fills_u * UNIT * COST

    for q in range(j, len(rows)):
        t, o, h, l, c, _ = rows[q]
        fav_px, adv_px = (h, l) if side == "LONG" else (l, h)
        avg = sum(pp * uu for pp, uu in pos) / sum(uu for _, uu in pos)
        worst = max(worst, (avg - adv_px) / avg * sg * 100)
        # 1) 손절(불리 먼저)
        if (side == "LONG" and l <= sl) or (side == "SHORT" and h >= sl):
            px = min(o, sl) if side == "LONG" else max(o, sl)
            return {"pnl": close_all(px), "why": "BE" if be_on and sl == e else "SL", "out": t + H, "worst": worst, "added": added}
        # 2) 부분 익절
        fav_now = (fav_px - e) / e * sg * 100
        if rule.get("pt") and not partial_done and fav_now >= rule["pt"]:
            px = e * (1 + sg * rule["pt"] / 100)
            for x in pos:
                realized += x[1] * 0.5 * UNIT * (px - x[0]) / x[0] * sg
                fills_u += x[1] * 0.5
                x[1] *= 0.5
            partial_done = True
            if rule.get("pt_rest") == "tr":
                tr_z = rule["pt_z"]
        # 3) 익절
        if not (partial_done and rule.get("pt_rest") == "tr"):
            if (side == "LONG" and h >= tp) or (side == "SHORT" and l <= tp):
                return {"pnl": close_all(tp), "why": "TP", "out": t + H, "worst": worst, "added": added}
        # 봉 마감 판정
        best = max(best, h) if side == "LONG" else min(best, l)
        max_fav = max(max_fav, (best - e) / e * sg * 100)
        if rule.get("be") and max_fav >= rule["be"]:
            be_on = True
            sl = max(sl, e) if side == "LONG" else min(sl, e)
        ret = (best - c) / best * sg * 100        # 최유리가 대비 되돌림 %
        why = None
        if tr_z and max_fav >= (rule.get("pt") if partial_done and rule.get("pt_rest") == "tr" else tr_z) and ret >= tr_z:
            why = "TR"
        if trp_z and ret >= trp_z:
            why = "TRp"
        if rule.get("mom") and (t + H) % (4 * H) == 0:
            if (side == "SHORT" and c > en["peak"]) or (side == "LONG" and c < en["brk"]):
                why = "MOM"
        in_profit = (c - e) * sg > 0
        if rule.get("m1h") and in_profit and q >= 1:
            mm, ss = m1[0], m1[1]
            if side == "SHORT" and mm[q - 1] <= ss[q - 1] and mm[q] > ss[q]:
                why = "M1H"
            if side == "LONG" and mm[q - 1] >= ss[q - 1] and mm[q] < ss[q]:
                why = "M1H"
        if rule.get("m4h") and in_profit and (t + H) % (4 * H) == 0:
            k = h4["idx"].get(t + H - 4 * H)
            if k is not None and k >= 3:
                hs = h4["hist"]
                if side == "SHORT" and hs[k] < 0 and hs[k] > hs[k - 1] > hs[k - 2] > hs[k - 3]:
                    why = "M4H"
                if side == "LONG" and hs[k] > 0 and hs[k] < hs[k - 1] < hs[k - 2] < hs[k - 3]:
                    why = "M4H"
        if rule.get("time") and t + H - en["T"] >= rule["time"][0] * H and max_fav < rule["time"][1]:
            why = "TIME"
        if why is None and t + H - en["T"] >= hold_ms:
            why = "EXP"
        if why:
            return {"pnl": close_all(c), "why": why, "out": t + H, "worst": worst, "added": added}
        # 추가(Fix 514)
        if rule.get("add") and not added:
            adv_c = (e - c) / e * sg * 100
            beyond = (c <= sl) if side == "LONG" else (c >= sl)
            if adv_c >= 10 and not beyond:
                pos.append([c, float(rule["add"])]); fills_u += rule["add"]; added = True
    return None


def stats(tr, mid):
    tr = sorted(tr, key=lambda x: x["out"])
    n = len(tr)
    if not n:
        return {"n": 0}
    cum = pk = dd = 0.0
    for x in tr:
        cum += x["pnl"]; pk = max(pk, cum); dd = min(dd, cum - pk)
    return {"n": n, "합계": round(sum(x["pnl"] for x in tr), 1), "승률": round(100 * sum(x["pnl"] > 0 for x in tr) / n, 1),
            "최악": round(min(x["pnl"] for x in tr), 1), "최대낙폭": round(dd, 1),
            "앞": round(sum(x["pnl"] for x in tr if x["T"] < mid), 1), "뒤": round(sum(x["pnl"] for x in tr if x["T"] >= mid), 1),
            "청산사유": {w: sum(x["why"] == w for x in tr) for w in sorted({x["why"] for x in tr})}}


RULES = {"기준": {}}
for x in (4, 6, 8):
    RULES[f"BE {x}"] = {"be": x}
for y in (5, 8):
    RULES[f"PT {y}/tp"] = {"pt": y, "pt_rest": "tp"}
    for z in (5, 8):
        RULES[f"PT {y}/tr {z}"] = {"pt": y, "pt_rest": "tr", "pt_z": z}
for z in (5, 8, 10):
    RULES[f"TR {z}"] = {"tr": z}
    RULES[f"TRp {z}"] = {"trp": z}
RULES["MOM"] = {"mom": 1}
RULES["M1H"] = {"m1h": 1}
RULES["M4H"] = {"m4h": 1}
for hh in (48, 72):
    for x in (4, 6, 8):
        RULES[f"TIME {hh}/{x}"] = {"time": (hh, x)}
for k in (2, 3):
    RULES[f"ADD x{k}"] = {"add": k}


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
    out = {"t0": t0, "t1": t1, "symbols": len(data), "sets": {}}
    combos_extra = json.loads(os.environ.get("COMBOS", "{}"))
    rules = {**RULES, **combos_extra}
    for setname, kw in (("운영 4H", {}), ("4hx 완화", A.RELAX[3][1])):
        p = replace(PF.Params(), **kw)
        ens = []
        for s, b in bars.items():
            sig = [PF.is_peak_signal(b, i, p) for i in range(len(b))]
            ens += entries_x(s, b, sig, p)
        cache = {}
        res = {}
        for side in ("SHORT", "LONG"):
            sub = [x for x in ens if x["side"] == side]
            for rn, rule in rules.items():
                tr = []
                for en in sub:
                    s = en["sym"]; rows = data[s]
                    if s not in cache:
                        cl = [r[4] for r in rows]
                        mm, ss, _ = macd(cl)
                        b4 = M.agg(rows, 4, 0)
                        _, _, hs = macd([x["c"] if isinstance(x, dict) else x[4] for x in b4])
                        t4 = [(x["t"] if isinstance(x, dict) else x[0]) for x in b4]
                        cache[s] = ((mm, ss), {"hist": hs, "idx": {t: k for k, t in enumerate(t4)}})
                    j = idx[s].get(en["T"])
                    if j is None:
                        continue
                    r = manage(rows, j, en, rule, cache[s][0], cache[s][1], p.hold_ms)
                    if r:
                        tr.append({**r, "T": en["T"], "sym": s})
                res[f"{side}|{rn}"] = stats(tr, mid)
        out["sets"][setname] = res
        for side in ("SHORT", "LONG"):
            b0 = res[f"{side}|기준"]
            print(f"\n## {setname} {side} 기준 n{b0['n']} 합{b0['합계']:+.0f} 승{b0['승률']} 최악{b0['최악']:+.0f} 낙폭{b0['최대낙폭']:+.0f} 앞{b0['앞']:+.0f} 뒤{b0['뒤']:+.0f}", flush=True)
            for rn in rules:
                v = res[f"{side}|{rn}"]
                if not v.get("n"):
                    continue
                both = "★" if v["앞"] > b0["앞"] and v["뒤"] > b0["뒤"] else " "
                print(f" {both} {rn:14s} n{v['n']:3d} 합{v['합계']:+7.0f} Δ{v['합계'] - b0['합계']:+6.0f} 승{v['승률']:5.1f} 최악{v['최악']:+5.0f} 낙폭{v['최대낙폭']:+5.0f} 앞{v['앞']:+5.0f} 뒤{v['뒤']:+5.0f} {v['청산사유']}", flush=True)
    json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "pump_manage_study_2026_12_07.json"), "w", encoding="utf-8"),
              ensure_ascii=False)


if __name__ == "__main__":
    main()
