"""급등 정점 — Fix 511 필터 뒤 남은 거래로 다음 개선 후보 찾기 (2026-12-05 사장님 「감시하고 이전 거래를 분석해서 수익이 있는 로직으로」).
자료 = pump_sl_trades_2026_12_04.json (180일 · 운영 판정 부품 재생). 앞/뒤 반기 둘 다 좋아야 후보."""
import json
d = json.load(open("pump_sl_trades_2026_12_04.json", encoding="utf-8"))
mid = (d["t0"] + d["t1"]) / 2
CUR = {("4H", "LONG"): lambda f: f["dip"] <= 30, ("1h", "LONG"): lambda f: f["dip"] <= 30,
       ("1h", "SHORT"): lambda f: f["dd_pk"] >= 12, ("1d", "LONG"): lambda f: f["dip"] <= 30}
FEAT = ["bars", "rise", "dd_pk", "dip", "brk", "rsi", "bbw", "pos", "body", "rng", "from_lo", "btc24", "btc72", "sl_pct"]
def s(xs):
    a = [x["roi"] for x in xs if x["t"] < mid]; b = [x["roi"] for x in xs if x["t"] >= mid]
    return len(xs), sum(a) + sum(b), sum(a), sum(b)
for fam, tr in d["fams"].items():
    for side in ("SHORT", "LONG"):
        keep = CUR.get((fam, side), lambda f: True)
        t = [x for x in tr if x["side"] == side and keep(x["f"])]
        n, tot, a, b = s(t)
        print(f"\n## {fam} {side} 현재 n{n} 합{tot:+.0f} ({a:+.0f}/{b:+.0f}) 평균{tot/max(n,1):+.1f} 손절{sum(x['why']=='SL' for x in t)}")
        if n < 15: continue
        for k in FEAT:
            v = sorted(x["f"][k] for x in t if x["f"].get(k) is not None)
            if len(v) < 15: continue
            for q in (v[len(v)//3], v[2*len(v)//3]):
                for op in ("<=", ">"):
                    sel = [x for x in t if x["f"].get(k) is not None and ((x["f"][k] <= q) if op == "<=" else (x["f"][k] > q))]
                    drop = [x for x in t if x not in sel]
                    n2, t2, a2, b2 = s(sel)
                    if n2 >= 8 and a2 > a and b2 > b and t2 - tot > 0.15 * abs(tot) + 20:
                        print(f"  keep {k}{op}{q:g}: n{n2} 합{t2:+.0f} ({a2:+.0f}/{b2:+.0f}) 평균{t2/n2:+.1f} | 버림 n{len(drop)} {s(drop)[1]:+.0f}")
