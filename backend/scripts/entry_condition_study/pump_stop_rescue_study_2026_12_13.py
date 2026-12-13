"""급등 정점 SHORT · 돌파 LONG 4H(Fix 498·501) — 손절 시점에 증거금 50% 를 더 넣으면? (2026-12-13 사장님
「청산되는 시점에 초기 진입금액의 50% 증거금 투자를 하고 싶어 … 1500 투자금에-50%는 750인데 이건 괜찮은것 같아 분석해줘」).
연구 전용 · 주문 없음 · 판정 무변경.

진입·자료·비용 = pump_tp_variants_study_2026_12_09 와 같다(1시간봉 180일 · SHORT 54 · LONG 13 · 체결당 0.1% · 펀딩 미반영).
익절 = 지금 실주문 값(TP1 25 · +5 간격 사다리 · 남은 수량 25%씩 · 고점 대비 5%p 되돌림에 전량). 돈 = 증거금 1,000 × 2배.
손절가에 처음 닿은 순간(익절 전일 때만) 할 일:
  now    그대로 손절(현재)
  A      증거금 500 만 추가(수량 그대로) · 총손실 750 에서 손절
  B      증거금 500 으로 포지션 추가(명목 1,000, 손절가에 체결) · 평균 단가 기준 익절 · 총손실 750 에서 손절
  Ax/Bx  같은 추가 뒤 손절 없음(강제청산까지) — D-132 「증거금 넣은 인스턴스는 손절 안 함」 이 그대로일 때의 위험 확인
  cutNN  추가 없이 손절만 원금 NN% 로 당김(원래 더 가까우면 원래 값)
같은 1시간봉 안에서는 보수적으로: 손절 닿음 → 추가 → 같은 봉 고가가 새 손절에도 닿으면 바로 손절, 그 봉에서 익절은 인정 안 함.
강제청산 ≈ 넣은 증거금의 98% 손실로 근사.
"""
import glob, json, os, random, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pump_tp_variants_study_2026_12_09 as T
from pump_tp_variants_study_2026_12_09 import A, M, PF, H
M0, LEV, COST = 1000.0, 2, 0.001
LADDER = T.ladder(25)


def sim(rows, j, en, mode):
    e0, sg = en["e"], (1 if en["side"] == "LONG" else -1)
    q0 = M0 * LEV / e0
    qty, avg, real = q0, e0, -M0 * LEV * COST
    margin, sl, resc, k, peak, armed = M0, en["sl"], False, 0, -1e9, False
    if mode.startswith("cut"):
        r = float(mode[3:]) / (100 * LEV)
        sl = max(sl, e0 * (1 - r)) if sg > 0 else min(sl, e0 * (1 + r))
    roi = lambda px: (px - avg) / avg * sg * 100 * LEV
    pxr = lambda r: avg * (1 + sg * r / (100 * LEV))
    loss_px = lambda lim: avg - sg * lim / qty      # 총손실(수수료 제외) = lim 인 가격
    out = lambda px, why, t: {"pnl": real + qty * (px - avg) * sg - qty * px * COST, "why": why, "out": t + H, "resc": resc, "margin": margin}
    for q in range(j, len(rows)):
        t, o, h, l, c, _ = rows[q]
        adv, fav = (l, h) if sg > 0 else (h, l)
        hit = lambda s: adv <= s if sg > 0 else adv >= s
        worse = lambda s: min(o, s) if sg > 0 else max(o, s)
        fresh = False
        if hit(sl):
            px = worse(sl)
            if mode == "now" or mode.startswith("cut") or k or resc:
                return out(px, "LIQ" if resc and mode[-1] == "x" else "SL", t)
            resc = fresh = True
            margin = M0 * 1.5
            if mode[0] == "B":
                add = 500.0 * LEV / px
                avg = (qty * avg + add * px) / (qty + add); qty += add; real -= 500.0 * LEV * COST
            sl = loss_px(margin * 0.98 if mode[-1] == "x" else margin * 0.5)
            if hit(sl):
                return out(sl, "LIQ" if mode[-1] == "x" else "SL", t)
        if armed and roi(adv) <= peak - 5:
            px = pxr(peak - 5); return out(min(px, o) if sg > 0 else max(px, o), f"TRAIL", t)
        if not fresh:
            while k < len(LADDER) and (fav >= pxr(LADDER[k]) if sg > 0 else fav <= pxr(LADDER[k])):
                p = pxr(LADDER[k]); part = qty * 0.25
                real += part * (p - avg) * sg - part * p * COST; qty -= part; k += 1
            peak = max(peak, roi(fav)); armed = k >= 1
            if armed and roi(c) <= peak - 5:
                return out(c, "TRAIL", t)
    return out(rows[-1][4], "OPEN", rows[-1][0])


def maxstats(tr, mid):
    n = len(tr); w = [x["pnl"] for x in tr if x["pnl"] > 0]; ls = [x["pnl"] for x in tr if x["pnl"] <= 0]
    cum = pk = dd = 0.0
    for x in sorted(tr, key=lambda z: z["out"]):
        cum += x["pnl"]; pk = max(pk, cum); dd = min(dd, cum - pk)
    aw, al = sum(w) / max(1, len(w)), -sum(ls) / max(1, len(ls))
    rs = [x for x in tr if x["resc"]]
    return dict(n=n, total=round(cum), win=round(100 * len(w) / n, 1), wl=f"{len(w)}:{len(ls)}", avgW=round(aw), avgL=round(al), be=round(100 * al / (al + aw), 1) if aw + al else None,
                worst=round(min(x["pnl"] for x in tr)), dd=round(dd), front=round(sum(x["pnl"] for x in tr if x["T"] < mid)), back=round(sum(x["pnl"] for x in tr if x["T"] >= mid)),
                resc=len(rs), resc_win=sum(x["pnl"] > 0 for x in rs), resc_sum=round(sum(x["pnl"] for x in rs)), open=sum(x["why"] == "OPEN" for x in tr), liq=sum(x["why"] == "LIQ" for x in tr))


def main():
    data = {}
    for f in sorted(glob.glob(os.path.join(M.D, "*.json"))):
        rows = json.load(open(f))
        if len(rows) >= 240: data[os.path.basename(f)[:-5]] = rows
    t0 = min(r[0][0] for r in data.values()); t1 = max(r[-1][0] for r in data.values()) + H; mid = (t0 + t1) / 2
    p = PF.Params(); ens = []; idx = {s: {r[0]: k for k, r in enumerate(rows)} for s, rows in data.items()}
    for s, rows in data.items():
        b = PF.indicators(M.agg(rows, 4, 0)); ens += A.entries(s, b, [PF.is_peak_signal(b, i, p) for i in range(len(b))], p, False)
    ens = [x for x in ens if idx[x["sym"]].get(x["T"]) is not None]
    res = {}; import datetime as D
    print("entries", len(ens), D.datetime.fromtimestamp(t0/1000), D.datetime.fromtimestamp(t1/1000), "stop roi median", sorted(abs(x["sl"]/x["e"]-1)*200 for x in ens)[len(ens)//2])
    for mode in ("now", "A", "B", "Ax", "Bx", "cut40", "cut35", "cut30", "cut25"):
        raw = [{**sim(data[x["sym"]], idx[x["sym"]][x["T"]], x, mode), "T": x["T"], "sym": x["sym"], "side": x["side"]} for x in ens]
        tr, _ = T.portfolio(raw)
        res[mode] = {"all": maxstats(tr, mid), "short": maxstats([x for x in tr if x["side"] == "SHORT"], mid), "raw_short": maxstats([x for x in raw if x["side"] == "SHORT"], mid), "trades": raw}
    for g in ("all", "short", "raw_short"):
        print("##", g)
        for m, v in res.items(): print(f"{m:6s}", v[g])
    base = {(x["sym"], x["T"]): x for x in res["now"]["trades"]}
    for m in ("A", "B"):
        d = [x["pnl"] - base[(x["sym"], x["T"])]["pnl"] for x in res[m]["trades"]]
        r = random.Random(7); s = sorted(sum(r.choice(d) for _ in d) for _ in range(4000))
        print(m, "delta", round(sum(d)), "boot5/95", round(s[200]), round(s[3800]))
        print([(x["sym"], x["side"], round(base[(x["sym"], x["T"])]["pnl"]), round(x["pnl"]), x["why"]) for x in res[m]["trades"] if x["resc"]])
    json.dump(res, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "pump_stop_rescue_study_2026_12_13.json"), "w"))


if __name__ == "__main__":
    main()
