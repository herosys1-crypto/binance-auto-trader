"""급등 정점 4H 완화(4hx) — 실주문 익절 사다리로 과거 재생 (2026-12-08 사장님 「4H 완화 가족 실주문 경로 개발해주고
과거 데이타로 검증해서로직을 완성해줘」). 연구 전용 · 판정 무변경.

앞 연구(pump_relax_filter_study_2026_12_07)는 그림자 청산(익절가 한 번에)만 봤다. 실주문 인스턴스는 다르게 청산한다:
  · 익절 = ROI +25/30/35/40 (레버 2 → 가격 12.5/15/17.5/20%) 에서 25%씩 (Fix 501 TP_START_ROI · 템플릿 사다리)
  · 손절 = 그림자 손절가 그대로(force_sl_roi = 손절 가격폭 × 2) · 기한 없음
  · 엔진이 TP1 뒤 손절을 본전으로 옮기는지는 인스턴스 설정 따라 다르다 → 두 경우(고정 / TP1 뒤 본전) 모두 계산
같은 1시간봉에 손절·익절이 함께 닿으면 손절 먼저(보수적).
포트폴리오: 실주문 4H(운영 기준)가 그 종목을 들고 있으면 4hx 는 건너뛴다 · 4hx 동시 보유 3 상한 · 기한 없음이라 자료 끝 = 종가 평가.
돈 = 증거금 100 · 레버 2 · 체결당 0.1%. 출력 화면 + pump_4hx_live_study_2026_12_08.json
"""
import glob
import json
import os
import sys
from dataclasses import replace

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pump_add_study_2026_12_07 as A  # noqa: E402
import pump_relax_filter_study_2026_12_07 as R  # noqa: E402
from pump_add_study_2026_12_07 import PF, M, H  # noqa: E402

LADDER = (0.125, 0.15, 0.175, 0.20)   # 가격 이동 = ROI 25/30/35/40 ÷ 레버 2
MAXC = 3


def ladder_path(rows, idx, en, *, be_after_tp1, hold_ms=None, ladder=LADDER, sl=None):
    side, e = en["side"], en["e"]
    sgn = 1 if side == "LONG" else -1
    s_l = en["sl"] if sl is None else sl
    j = idx.get(en["T"])
    if j is None:
        return None
    rem, real, k = 1.0, 0.0, 0
    tps = [e * (1 + sgn * m) for m in ladder]
    for q in range(j, len(rows)):
        t, o, h, l, c, _ = rows[q]
        hit_sl = (l <= s_l) if side == "LONG" else (h >= s_l)
        if hit_sl:
            ex = min(o, s_l) if side == "LONG" else max(o, s_l)
            real += rem * A.UNIT * ((ex - e) / e * sgn) - rem * A.UNIT * A.COST
            return {"pnl": real - A.UNIT * A.COST, "why": "SL" if k == 0 else f"SL+TP{k}", "out": t + H, "tp_n": k}
        while k < len(tps) and ((h >= tps[k]) if side == "LONG" else (l <= tps[k])):
            part = 0.25
            real += part * A.UNIT * ((tps[k] - e) / e * sgn) - part * A.UNIT * A.COST
            rem -= part; k += 1
            if k == 1 and be_after_tp1:
                s_l = e
        if rem <= 1e-9:
            return {"pnl": real - A.UNIT * A.COST, "why": "TP4", "out": t + H, "tp_n": k}
        if hold_ms and t + H - en["T"] >= hold_ms:
            real += rem * A.UNIT * ((c - e) / e * sgn) - rem * A.UNIT * A.COST
            return {"pnl": real - A.UNIT * A.COST, "why": "EXP", "out": t + H, "tp_n": k}
    c = rows[-1][4]
    real += rem * A.UNIT * ((c - e) / e * sgn)
    return {"pnl": real - A.UNIT * A.COST - rem * A.UNIT * A.COST, "why": "OPEN", "out": rows[-1][0] + H, "tp_n": k}


ENGINE_TPS = tuple(0.125 + 0.025 * k for k in range(16))   # ROI 25,30,…,100 ÷ 레버 2 (엔진 TP1 25 + 5씩 자동 연장 TP20 까지)


def engine_path(rows, idx, en, *, retrace_roi=5.0, sl=None):
    """실제 엔진(코드 확인 12/08): TP 단계마다 **남은 수량의 25%** · TP1 뒤 ROI 고점 대비 retrace_roi %p 되돌림이면 잔량 전량(트레일링) ·
    강제 손절(ROI) 은 끝까지 · 본전 이동 없음. 1시간봉 안 순서(보수적): 손절 → 직전까지 고점 기준 트레일링 → 유리한 끝 TP·고점 갱신 → 종가 트레일링."""
    side, e = en["side"], en["e"]
    sgn = 1 if side == "LONG" else -1
    s_l = en["sl"] if sl is None else sl
    j = idx.get(en["T"])
    if j is None:
        return None
    rem, real, k, peak = 1.0, 0.0, 0, None
    tps = [e * (1 + sgn * m) for m in ENGINE_TPS]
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
        if k >= 1 and roi(adv) <= peak - retrace_roi:
            px = e * (1 + sgn * (peak - retrace_roi) / 200)
            px = min(px, o) if side == "LONG" else max(px, o)       # 갭이면 시가
            return close_all(px, f"TRAIL+TP{k}", t)
        while k < len(tps) and ((fav >= tps[k]) if side == "LONG" else (fav <= tps[k])):
            part = rem * 0.25
            real += part * A.UNIT * ((tps[k] - e) / e * sgn) - part * A.UNIT * A.COST
            rem -= part; k += 1
        if k >= 1:
            peak = max(peak if peak is not None else -1e9, roi(fav))
            if roi(c) <= peak - retrace_roi:
                return close_all(c, f"TRAIL+TP{k}", t)
    c = rows[-1][4]
    real += rem * A.UNIT * ((c - e) / e * sgn)
    return {"pnl": real - A.UNIT * A.COST - rem * A.UNIT * A.COST, "why": "OPEN", "out": rows[-1][0] + H, "tp_n": k}


def st(tr, mid):
    s = R.st(tr, mid)
    if tr:
        s["손절"] = sum(x["why"] == "SL" for x in tr)
        s["열림"] = sum(x["why"] == "OPEN" for x in tr)
        s["TP1이상"] = sum(x.get("tp_n", 0) >= 1 for x in tr)
        mon = {}
        for x in tr:
            m = __import__("datetime").datetime.fromtimestamp(x["T"] / 1000, __import__("datetime").timezone.utc).strftime("%Y-%m")
            mon[m] = round(mon.get(m, 0) + x["pnl"], 1)
        s["월별"] = dict(sorted(mon.items()))
    return s


def portfolio(cands, live_hold):
    """시간순 · 4H 실주문이 들고 있는 종목 건너뜀 · 동시 3 상한. live_hold = {sym: [(in, out)]}."""
    taken, open_ = [], []
    skip_live = skip_cap = skip_same = 0
    for x in sorted(cands, key=lambda z: z["T"]):
        open_ = [y for y in open_ if y["out"] > x["T"]]
        if any(a <= x["T"] < b for a, b in live_hold.get(x["sym"], [])):
            skip_live += 1; continue
        if any(y["sym"] == x["sym"] for y in open_):
            skip_same += 1; continue
        if len(open_) >= MAXC:
            skip_cap += 1; continue
        taken.append(x); open_.append(x)
    return taken, {"4H보유로건너뜀": skip_live, "같은종목": skip_same, "동시3초과": skip_cap}


def combined(tr4h, tr4x, sides4x="SHORT"):
    """운영 규칙 그대로: 두 가족 시간순 · 한 종목은 한 가족만(먼저 든 쪽) · 가족별 동시 3 · 4hx 는 sides4x 만."""
    ev = [("4h", x) for x in tr4h] + [("4hx", x) for x in tr4x if sides4x == "BOTH" or x["side"] == sides4x]
    ev.sort(key=lambda z: (z[1]["T"], z[0] != "4h"))          # 같은 시각이면 4H 먼저(검증된 가족)
    open_, taken = [], {"4h": [], "4hx": []}
    skip = {"4h": {"종목": 0, "상한": 0}, "4hx": {"종목": 0, "상한": 0}}
    for fam, x in ev:
        open_ = [(f, y) for f, y in open_ if y["out"] > x["T"]]
        if any(y["sym"] == x["sym"] for _, y in open_):
            skip[fam]["종목"] += 1; continue
        if sum(f == fam for f, _ in open_) >= MAXC:
            skip[fam]["상한"] += 1; continue
        taken[fam].append(x); open_.append((fam, x))
    return taken, skip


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
            k = (r[0] // H // 4) * 4 * H
            vol[k] = vol.get(k, 0) + r[5]
        for x in b:
            x["v"] = vol.get(x["t"], 0)
        return PF.indicators(b)

    bars = {s: agg_v(rows) for s, rows in data.items()}
    idx = {s: {r[0]: k for k, r in enumerate(rows)} for s, rows in data.items()}
    ens = {}
    for name, kw in (("live", {}), ("4hx", R.RELAX_KW)):
        p = replace(PF.Params(), **kw)
        out = []
        for s, b in bars.items():
            sig = [PF.is_peak_signal(b, i, p) for i in range(len(b))]
            out += R.entries_f(s, b, sig, p, btc)
        ens[name] = out
    p = PF.Params()
    res = {"t0": t0, "t1": t1, "symbols": len(data), "n_entries": {k: len(v) for k, v in ens.items()}}

    def run(en, model):
        rows, ix = data[en["sym"]], idx[en["sym"]]
        if model == "shadow":
            r = A.run_path(rows, ix, en, "none", 0, "tp_avg", p.hold_ms)
        elif model == "ladder_fixed":
            r = ladder_path(rows, ix, en, be_after_tp1=False)
        elif model == "ladder_be":
            r = ladder_path(rows, ix, en, be_after_tp1=True)
        elif model == "engine":
            r = engine_path(rows, ix, en)
        elif model.startswith("engine_tr"):
            r = engine_path(rows, ix, en, retrace_roi=float(model[9:]))
        elif model == "engine_none":
            r = engine_path(rows, ix, en, retrace_roi=1e9)
        elif model == "ladder_fixed_sl12":   # SHORT 손절 = 고점 +12% (앞 연구 최고 변형)
            sl = min(en["peak"] * 1.12, en["e"] * (1 + p.short_max_sl)) if en["side"] == "SHORT" else None
            r = ladder_path(rows, ix, en, be_after_tp1=False, sl=sl)
        elif model == "ladder_be_sl12":
            sl = min(en["peak"] * 1.12, en["e"] * (1 + p.short_max_sl)) if en["side"] == "SHORT" else None
            r = ladder_path(rows, ix, en, be_after_tp1=True, sl=sl)
        return None if r is None else {**en, **r}

    models = ("shadow", "engine", "engine_tr10", "engine_tr20", "engine_tr40", "engine_none", "ladder_fixed")
    # 4H 실주문 보유 구간 (실주문 경로 = ladder_fixed 로 본다 · 기한 없음)
    live_tr = [r for r in (run(en, "engine") for en in ens["live"]) if r]
    live_hold = {}
    for x in live_tr:
        live_hold.setdefault(x["sym"], []).append((x["T"], x["out"]))
    live_keys = {(x["sym"], x["side"], x["T"]) for x in ens["live"]}
    near = lambda x: any(x["sym"] == s and x["side"] == sd and abs(x["T"] - t) <= 2 * 86_400_000 for s, sd, t in live_keys)
    res["models"] = {}
    for model in models:
        trs = {"live": [r for r in (run(en, model) for en in ens["live"]) if r],
               "4hx": [r for r in (run(en, model) for en in ens["4hx"]) if r]}
        trs["added"] = [x for x in trs["4hx"] if not near(x)]
        port, skips = portfolio(trs["added"], live_hold)
        trs["added_port"] = port
        trs["added_port_LONGwick4.3"] = [x for x in port if x["side"] == "SHORT" or (x["f"].get("wick") or 0) <= 4.3]
        out = {}
        for k, tr in trs.items():
            for side in ("SHORT", "LONG", "ALL"):
                sub = [x for x in tr if side == "ALL" or x["side"] == side]
                out[f"{k}|{side}"] = st(sub, mid)
        out["skips"] = skips
        if model == "engine":
            out["trades_added_port"] = [{"sym": x["sym"], "side": x["side"], "T": x["T"], "pnl": round(x["pnl"], 1), "why": x["why"],
                                         "wick": x["f"].get("wick")} for x in sorted(port, key=lambda z: z["T"])]
        res["models"][model] = out
        print(f"\n## {model}  (건너뜀 {skips})")
        for k in ("live", "4hx", "added", "added_port", "added_port_LONGwick4.3"):
            for side in ("SHORT", "LONG", "ALL"):
                v = out[f"{k}|{side}"]
                if v["n"]:
                    print(f"  {k:24s} {side:5s} n{v['n']:4d} 합{v['합계']:+8.1f} 승{v['승률']} 최악{v['최악']:+.1f} 낙폭{v['낙폭']:+.1f} "
                          f"앞{v['앞']:+.1f} 뒤{v['뒤']:+.1f} 손절{v.get('손절')} 열림{v.get('열림')}")
    res["combined"] = {}
    print("\n## 운영 규칙 합본 (4H + 4hx · 한 종목 한 가족 · 가족별 동시 3)")
    for model in ("engine", "engine_tr10", "engine_tr20", "engine_tr40", "engine_none"):
        t4 = [r for r in (run(en, model) for en in ens["live"]) if r]
        tx = [r for r in (run(en, model) for en in ens["4hx"]) if r]
        alone, _ = combined(t4, [], "SHORT")
        for sides in ("SHORT", "BOTH"):
            taken, skip = combined(t4, tx, sides)
            both = taken["4h"] + taken["4hx"]
            out = {"4H단독": st(alone["4h"], mid), "합본": st(both, mid), "합본_4H몫": st(taken["4h"], mid),
                   "합본_4hx몫": st(taken["4hx"], mid), "건너뜀": skip}
            res["combined"][f"{model}|4hx={sides}"] = out
            for k in ("4H단독", "합본", "합본_4H몫", "합본_4hx몫"):
                v = out[k]
                print(f"  {model:13s} 4hx={sides:5s} {k:8s} n{v['n']:4d} 합{v['합계']:+8.1f} 승{v['승률']} 최악{v['최악']:+.1f} "
                      f"낙폭{v['낙폭']:+.1f} 앞{v['앞']:+.1f} 뒤{v['뒤']:+.1f}")
            print(f"    건너뜀 {skip}")
    json.dump(res, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "pump_4hx_live_study_2026_12_08.json"), "w",
                        encoding="utf-8"), ensure_ascii=False, default=str)


if __name__ == "__main__":
    main()
