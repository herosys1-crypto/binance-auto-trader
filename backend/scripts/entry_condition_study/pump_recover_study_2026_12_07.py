"""급등 정점 4시간봉 — 조건 완화 1차 진입 + 「손실 난 뒤 기다렸다가 한 번 2~3배 재진입」 연구 (2026-12-07 사장님
「손실이 발생하는 경우를 찾아서 그런 경우 기다렸다가 한번정도 초기 증거금의 2-3배 포지션 진입해서 수익을 만들수 있는 경우가 있으면
추가로 로직을 만들고 싶어 많은 포지션 진입으로 안전적인 수익을 추고하고 싶어」). 연구 전용 · 판정 무변경.

1차 진입·청산 = pump_add_study_2026_12_07.py 의 entries()/run_path() (운영 판정 부품 · 1시간봉 청산 · 비용 체결당 0.1%).
1차가 손실(실현 손익 < 0)로 끝나면 그 청산 시각 뒤 4H 마감에서만 재진입 조건을 본다(그 봉 마감에 결정 = 미래 참조 없음).
재진입은 종목당 한 번 · 증거금 k × 100 (k = 2, 3) · 손절·익절 비율은 1차와 같다(LONG −15/+25 · SHORT 최근 고점+2% (최대 +25%)/−12.5%).
기다리는 창 = 청산 뒤 4H 30봉(5일) (Claude가 정함). 재진입 규칙(같은 방향 / 반대 방향):
  same_e3     : 1차 SHORT 손절 → 새 e3(MACD 히스토그램 2봉 감소) SHORT  · 1차 LONG 손절 → 4H 종가가 1차 진입가 위로 되찾으면 LONG
  same_retest : 1차 SHORT → 4H 음봉 종가가 1차 손절가 아래로 내려오면 SHORT(돌파 실패 확인) · 1차 LONG → 같은 되찾기 + 양봉
  flip_now    : 손절 뒤 첫 4H 마감에 반대 방향 (SHORT 손절 → LONG · LONG 손절 → SHORT)
  flip_conf   : 반대 방향을 확인 뒤 (SHORT 손절 → 4H 종가가 청산 뒤 최고가 갱신이면 LONG · LONG 손절 → e3 이면 SHORT)
대조군: 같은 규칙을 1차 「이익」 뒤에 적용한 결과 (손실 뒤라서 좋은지, 그냥 아무 때나 좋은지 가르기).
"""
import json
import os
import sys
from dataclasses import replace

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pump_add_study_2026_12_07 as A  # noqa: E402
from pump_add_study_2026_12_07 import PF, M, H  # noqa: E402
import glob  # noqa: E402

WAIT_BARS = 30
RULES = ["same_e3", "same_retest", "flip_now", "flip_conf"]
TF = 4 * H


def find_reentry(b, start_i, first, rule, p):
    """청산 뒤 4H 마감에서 재진입 자리 찾기 → (i, side) 또는 None."""
    side0 = first["side"]
    hi_since = None
    for i in range(start_i, min(len(b), start_i + WAIT_BARS)):
        x = b[i]
        hi_since = x["h"] if hi_since is None else max(hi_since, x["h"])
        if rule == "same_e3":
            if side0 == "SHORT" and PF.is_e3(b, i):
                return i, "SHORT"
            if side0 == "LONG" and x["c"] > first["e"]:
                return i, "LONG"
        elif rule == "same_retest":
            if side0 == "SHORT" and x["c"] < x["o"] and x["c"] < first["sl"]:
                return i, "SHORT"
            if side0 == "LONG" and x["c"] > x["o"] and x["c"] > first["e"]:
                return i, "LONG"
        elif rule == "flip_now":
            return i, ("LONG" if side0 == "SHORT" else "SHORT")
        elif rule == "flip_conf":
            if side0 == "SHORT" and i > start_i and x["c"] > max(y["h"] for y in b[start_i:i]):
                return i, "LONG"
            if side0 == "LONG" and PF.is_e3(b, i):
                return i, "SHORT"
    return None


def main():
    data = {}
    for f in sorted(glob.glob(os.path.join(M.D, "*.json"))):
        rows = json.load(open(f))
        if len(rows) >= 240:
            data[os.path.basename(f)[:-5]] = rows
    t0 = min(r[0][0] for r in data.values()); t1 = max(r[-1][0] for r in data.values()) + H
    mid = (t0 + t1) / 2
    days = (t1 - t0) / 86_400_000
    bars = {s: PF.indicators(M.agg(rows, 4, 0)) for s, rows in data.items()}
    idx = {s: {r[0]: k for k, r in enumerate(rows)} for s, rows in data.items()}
    tpos = {s: {x["t"] + TF: i for i, x in enumerate(b)} for s, b in bars.items()}
    out = {"t0": t0, "t1": t1, "days": round(days, 1), "symbols": len(data), "relax": {}}
    for name, kw, allow_prior in A.RELAX:
        p = replace(PF.Params(), **kw)
        firsts = []
        for s, b in bars.items():
            sig = [PF.is_peak_signal(b, i, p) for i in range(len(b))]
            for en in A.entries(s, b, sig, p, allow_prior):
                r = A.run_path(data[s], idx[s], en, "none", 0, "tp_avg", p.hold_ms)
                if r:
                    firsts.append({**en, **r})
        base = [{"pnl": x["pnl"], "T": x["T"], "out": x["out"], "why": x["why"], "added": None, "worst_adv": 0, "units": 1} for x in firsts]
        res = {"first": A.stats(base, mid)}
        res["first"]["LONG"] = A.stats([y for y, x in zip(base, firsts) if x["side"] == "LONG"], mid)
        res["first"]["SHORT"] = A.stats([y for y, x in zip(base, firsts) if x["side"] == "SHORT"], mid)
        res["losers"] = [{"sym": x["sym"], "side": x["side"], "pnl": round(x["pnl"], 1), "why": x["why"], **x["f"]} for x in firsts if x["pnl"] < 0]
        for after in ("loss", "win"):
            for rule in RULES:
                for k in (2, 3):
                    rec, combo_worst = [], []
                    for x in firsts:
                        if (x["pnl"] < 0) != (after == "loss"):
                            continue
                        b = bars[x["sym"]]
                        # 청산 시각 뒤 첫 4H 마감
                        start = None
                        for i in range(len(b)):
                            if b[i]["t"] + TF >= x["out"]:
                                start = i; break
                        if start is None:
                            continue
                        hit = find_reentry(b, start, x, rule, p)
                        if not hit:
                            continue
                        i, side = hit
                        e = b[i]["c"]
                        if side == "LONG":
                            sl, tp = e * (1 - p.long_sl), e * (1 + p.long_tp)
                        else:
                            pk = max(y["h"] for y in b[max(start - 3, 0):i + 1])
                            sl, tp = min(pk * (1 + p.short_peak_buf), e * (1 + p.short_max_sl)), e * (1 - p.short_tp)
                            if sl <= e:
                                sl = e * (1 + p.short_max_sl)
                        en = {"sym": x["sym"], "side": side, "T": b[i]["t"] + TF, "e": e, "sl": sl, "tp": tp}
                        r = A.run_path(data[x["sym"]], idx[x["sym"]], en, "none", 0, "tp_avg", p.hold_ms)
                        if not r:
                            continue
                        r = {**r, "pnl": r["pnl"] * k, "units": k, "T": en["T"], "side": side, "sym": x["sym"], "first_pnl": x["pnl"]}
                        rec.append(r)
                        combo_worst.append(x["pnl"] + r["pnl"])
                    st = A.stats(rec, mid)
                    st["1차+재진입 최악"] = round(min(combo_worst, default=0), 1)
                    st["회복(1차손실 메움)"] = sum(1 for r in rec if r["first_pnl"] + r["pnl"] >= 0)
                    st["재진입 LONG/SHORT"] = [sum(r["side"] == "LONG" for r in rec), sum(r["side"] == "SHORT" for r in rec)]
                    res[f"{after}|{rule}|x{k}"] = st
        out["relax"][name] = res
        f0 = res["first"]
        print(f"\n## {name}: 1차 n{f0['n']} ({f0['n'] / days * 180:.0f}/180일) 합{f0['합계']:+.0f} 승{f0['승률']} 최악{f0['최악']:+.0f} 낙폭{f0['최대낙폭']:+.0f} 앞{f0['앞']:+.0f} 뒤{f0['뒤']:+.0f} | 손실 {len(res['losers'])}", flush=True)
        for sd in ("LONG", "SHORT"):
            v = f0[sd]
            print(f"   1차 {sd}: n{v['n']} 합{v['합계']:+.0f} 승{v['승률']} 앞{v['앞']:+.0f} 뒤{v['뒤']:+.0f}")
        for key, v in res.items():
            if "|" in key:
                print(f"  {key:22s} n{v['n']:4d} 합{v['합계']:+7.0f} 승{v['승률']} 최악{v['최악']:+.0f} 낙폭{v['최대낙폭']:+.0f} 앞{v['앞']:+.0f} 뒤{v['뒤']:+.0f} 회복{v['회복(1차손실 메움)']} 1+2최악{v['1차+재진입 최악']:+.0f} L/S{v['재진입 LONG/SHORT']}")
    json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "pump_recover_study_2026_12_07.json"), "w", encoding="utf-8"),
              ensure_ascii=False)


if __name__ == "__main__":
    main()
