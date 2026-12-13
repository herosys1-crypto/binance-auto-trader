"""급등 정점 4H(Fix 498·501) — 「손절된 자리」에서 새로 들어가는 로직 연구 (2026-12-14 사장님
「fix 498.501 전략에서 실패하는 몇안되는 곳에서 진입할수 있는 로직을 만들어줘」). 연구 전용 · 주문 없음 · 판정 무변경.

1차 = 운영 진입(pump_add_study entries) + 실주문 청산(TP1 25 사다리·트레일 5·손절 원금 최대 −50%).
1차가 손절(SL)로 끝난 1시간봉 마감 뒤 10일 안에 한 번만 들어간다. 손절된 봉 자체는 쓰지 않는다(미래 참조 없음).
  같은 방향: same_now 바로 · same_up10/up20 손절가에서 10·20% 더 불리해지면 지정가 · same_back 1H 종가가 손절가 안쪽으로 복귀
             same_dd10/dd15 손절 뒤 극값에서 10·15% 되돌린 1H 종가 · same_e3 4H MACD 2봉 감소(LONG 은 2봉 증가)
  차트 해부 뒤 추가(앞 기간 결과를 보기 전에 정함): same_top2 손절 뒤 4H 종가가 손절가 너머로 마감한 적이 있고(2차 급등) 최근 6봉 RSI6 ≥ 75 뒤
             4H MACD 2봉 반대 · same_t24/t48 손절 24·48시간 뒤
  반대 방향: flip_now 바로 · flip_new 손절 뒤 첫 4H 마감 이후 새 극값 4H 종가 · flip_pull5 손절가보다 5% 유리한 지정가
청산: eng50 실주문 엔진·손절 −50%(가격 25%) · eng30 손절 −30%(가격 15%)  ← 둘뿐(Claude가 정함, 칸 수를 늘리지 않으려고)
돈 = 증거금 1,000 × 2배(1차와 같은 크기) · 체결당 0.1% · 펀딩 미반영.
대조군 = 같은 규칙을 「익절로 끝난 1차」 뒤에 적용. 손절 자리라서 좋은지 확인.
기간: old = 2024-12~2026-06(이번에 새로 모음 · 전략 고를 때 안 쓴 자료) / new = 2026-06~12.
채택 기준(자료를 보기 전에 정함 · Claude가 정함): 손절 뒤 n ≥ 30 · 합계 + · old 와 new 둘 다 + · 상위 3건 빼도 + · 부트스트랩 5% ≥ 0 ·
  4H 기본 가족과 완화(4hx) 가족 모두 + · 같은 규칙의 익절 뒤 대조군보다 건당 좋음.
"""
import glob, json, os, random, sys
from dataclasses import replace
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pump_stop_rescue_study_2026_12_13 as S
from pump_tp_variants_study_2026_12_09 import A, M, PF, H
HERE = os.path.dirname(os.path.abspath(__file__))
RULES = ["same_now", "same_up10", "same_up20", "same_back", "same_dd10", "same_dd15", "same_e3", "same_top2", "same_t24", "same_t48", "flip_now", "flip_new", "flip_pull5"]
EXITS = {"eng50": 0.25, "eng30": 0.15}
WAIT = 240 * H


def find(rows, j, b, tpos, first, rule):
    """j = 1차가 끝난 다음 1시간봉 위치 → (진입 봉 위치, 진입가, 방향) 또는 None. 진입 봉부터 청산 판정."""
    sg = 1 if first["side"] == "LONG" else -1; ref = first["ref"]; opp = "SHORT" if sg > 0 else "LONG"
    if j >= len(rows): return None
    if rule == "same_now": return j, rows[j][1], first["side"]
    if rule == "flip_now": return j, rows[j][1], opp
    if rule in ("same_t24", "same_t48"):
        q = j + int(rule[6:])
        return (q, rows[q][1], first["side"]) if q < len(rows) else None
    end = rows[j][0] + WAIT; ext = None; c4 = None; broke = None
    for q in range(j, len(rows) - 1):
        t, o, h, l, c, _ = rows[q]
        if t >= end: return None
        if rule.startswith("same_up") or rule == "flip_pull5":
            lv = ref * (1 - sg * (int(rule[7:]) / 100 if rule[0] == "s" else -0.05 * 1))
            if rule[0] == "s":                       # 더 불리한 쪽 지정가
                if (l <= lv if sg > 0 else h >= lv): return q, (min(o, lv) if sg > 0 else max(o, lv)), first["side"], True
            elif (h >= lv if sg > 0 else l <= lv):   # 반대 방향 진입: 되돌림을 기다린 지정가
                return q, (max(o, lv) if sg > 0 else min(o, lv)), opp, True
            continue
        adv = l if sg > 0 else h
        ext = adv if ext is None else (min(ext, adv) if sg > 0 else max(ext, adv))
        nxt = (q + 1, rows[q + 1][1])
        if rule == "same_back" and (c - ref) * sg > 0: return *nxt, first["side"]
        if rule.startswith("same_dd") and (c / ext - 1) * sg >= int(rule[7:]) / 100: return *nxt, first["side"]
        i = tpos.get(t + H)
        if i is not None and i >= 2:
            if rule == "same_e3":
                hs = [b[k]["hist"] for k in (i, i - 1, i - 2)]
                if (hs[0] - hs[1]) * sg > 0 and (hs[1] - hs[2]) * sg > 0: return *nxt, first["side"]
            if rule == "same_top2" and i >= 5:
                if broke is None and (b[i]["c"] - ref) * sg < 0: broke = i
                rs = [b[k]["rsi6"] or 50 for k in range(broke, i + 1)][-6:] if broke is not None else []
                hot = bool(rs) and (max(rs) >= 75 if sg < 0 else min(rs) <= 25)
                hs = [b[k]["hist"] for k in (i, i - 1, i - 2)]
                if hot and (hs[0] - hs[1]) * sg > 0 and (hs[1] - hs[2]) * sg > 0: return *nxt, first["side"]
            if rule == "flip_new":
                x = b[i]["c"]
                if c4 is not None and (x - c4) * sg < 0: return *nxt, opp
                c4 = x if c4 is None else (min(c4, x) if sg > 0 else max(c4, x))
    return None


def load(d):
    out = {}
    for f in sorted(glob.glob(os.path.join(HERE, d, "*.json"))):
        r = json.load(open(f))
        if len(r) >= 240: out[os.path.basename(f)[:-5]] = r
    return out


def run(data, per, fam, p, prior, recs, firsts):
    for s, rows in data.items():
        b = PF.indicators(M.agg(rows, 4, 0)); ix = {r[0]: k for k, r in enumerate(rows)}; tpos = {x["t"] + 4 * H: i for i, x in enumerate(b)}
        busy = 0
        for en in A.entries(s, b, [PF.is_peak_signal(b, i, p) for i in range(len(b))], p, prior):
            if en["T"] not in ix or en["T"] < busy: continue
            r = S.sim(rows, ix[en["T"]], en, "now")
            if r["why"] == "OPEN": continue
            busy = r["out"]
            base = dict(fam=fam, per=per, sym=s, side=en["side"], T=en["T"], out=r["out"], why=r["why"], p1=round(r["pnl"], 1), slp=en["f"]["sl_pct"])
            firsts.append(base)
            j = ix.get(r["out"])
            if j is None: continue
            first = {"side": en["side"], "ref": en["sl"] if r["why"] == "SL" else rows[j - 1][4]}
            for rule in RULES:
                hit = find(rows, j, b, tpos, first, rule)
                if not hit: continue
                q, e, side = hit[:3]
                for ex, w in EXITS.items():
                    e2 = {"side": side, "e": e, "sl": e * (1 - w) if side == "LONG" else e * (1 + w)}
                    if len(hit) == 4:      # 지정가 체결 봉: 그 봉에서 익절은 인정하지 않고 손절만 본다
                        t, o, h, l, c, _ = rows[q]; bad = l <= e2["sl"] if side == "LONG" else h >= e2["sl"]
                        x = S.sim([rows[q]], 0, {**e2}, "now") if bad else S.sim(rows, q + 1, e2, "now")
                    else: x = S.sim(rows, q, e2, "now")
                    recs.append({**base, "rule": rule, "ex": ex, "side2": side, "T2": rows[q][0], "p2": round(x["pnl"], 1), "why2": x["why"], "out2": x["out"]})


def st(v):
    if not v: return "n  0"
    p = [x["p2"] for x in v]; n = len(p); r = random.Random(7); bs = sorted(sum(r.choice(p) for _ in p) for _ in range(2000))
    o = sum(x["p2"] for x in v if x["per"] == "old"); no = sum(x["per"] == "old" for x in v)
    return (f"n{n:4d} 합{sum(p):+7.0f} 건당{sum(p)/n:+6.0f} 승{100*sum(y>0 for y in p)/n:3.0f}% | old {no:3d}건 {o:+6.0f} · new {n-no:3d}건 {sum(p)-o:+6.0f} | "
            f"상위3뺌 {sum(sorted(p)[:-3]):+6.0f} · 부트5% {bs[100]:+6.0f} · 최악 {min(p):+5.0f}")


def main():
    recs, firsts = [], []
    P0 = PF.Params()
    for per, d in (("old", "cache_1h_old"), ("new", "cache_1h_all")):
        data = load(d); print(per, "종목", len(data), flush=True)
        run(data, per, "4h", P0, False, recs, firsts)
        run(data, per, "4hx", replace(P0, rise48=1.5, rsi=75.0), False, recs, firsts)
    for fam in ("4h", "4hx"):
        for sd in ("ALL", "SHORT", "LONG"):
            for per in ("old", "new"):
                v = [x for x in firsts if x["fam"] == fam and x["per"] == per and sd in ("ALL", x["side"])]
                if v: print(f"1차 {fam:3s} {sd:5s} {per} n{len(v):4d} 합{sum(x['p1'] for x in v):+7.0f} 승{100*sum(x['p1']>0 for x in v)/len(v):3.0f}% 손절{sum(x['why']=='SL' for x in v)}")
    for fam in ("4h", "4hx"):
        for sd in ("SHORT", "LONG"):
            print(f"\n## {fam} 1차 {sd} 손절 뒤")
            for ru in RULES:
                for ex in EXITS:
                    g = lambda sl: [x for x in recs if x["fam"] == fam and x["side"] == sd and x["rule"] == ru and x["ex"] == ex and (x["why"] == "SL") == sl]
                    c = g(False)
                    print(f"{ru:10s} {ex} {st(g(True))} | 대조(익절 뒤) n{len(c)} 건당{sum(x['p2'] for x in c)/max(1,len(c)):+.0f}")
    json.dump({"firsts": firsts, "recs": recs}, open(os.path.join(HERE, "pump_after_stop_entry_study_2026_12_14.json"), "w"))


if __name__ == "__main__":
    main()
