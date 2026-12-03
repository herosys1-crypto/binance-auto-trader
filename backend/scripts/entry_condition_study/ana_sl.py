import json, statistics as S
d=json.load(open("pump_sl_trades_2026_12_04.json",encoding="utf-8"))
F=["bars","rise","dd_pk","dip","brk","rsi","bbw","pos","body","rng","from_lo","btc24","btc72","sl_pct"]
def med(xs):
    xs=[x for x in xs if x is not None]; return round(S.median(xs),2) if xs else None
for fam,tr in d["fams"].items():
    for side in ("SHORT","LONG"):
        t=[x for x in tr if x["side"]==side]
        sl=[x for x in t if x["why"]=="SL"]; ok=[x for x in t if x["why"]!="SL"]
        print(f"\n== {fam} {side} n={len(t)} SL={len(sl)} 합={sum(x['roi'] for x in t):.0f} SL합={sum(x['roi'] for x in sl):.0f}")
        for k in F:
            print(f"  {k:8} SL {med([x['f'][k] for x in sl])!s:>7}  나머지 {med([x['f'][k] for x in ok])!s:>7}")
        print("  prior SL", sum(x['f']['prior'] for x in sl), "/", len(sl), " 나머지", sum(x['f']['prior'] for x in ok), "/", len(ok))
        mfe=[max([p[1] for p in x["path"][:-1]] or [0]) for x in sl]
        print("  SL 전 최대 유리(%) :", sorted(round(m,1) for m in mfe))
        hrs=[(x["out"]-x["t"])/3.6e6 for x in sl]; print("  SL 까지 시간(h):", sorted(round(h) for h in hrs))
