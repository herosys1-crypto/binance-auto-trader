"""급등 정점 — 비트코인·주요 코인 장세별 검증 (2026-12-04 사장님 「비트코인과 주요 심볼코인의 움직임을 고려한 롱과 숏을 고려해서 검증해줘」).
진입 시각 직전(미래 없음) BTC·주요 5개(ETH SOL BNB XRP DOGE) 평균의 24h·72h·7일 수익률로 장세를 나눠 가족·방향별 성적을 본다.
보유 중(진입→청산) 같은 값도 참고로 본다(필터로는 못 씀). Fix 511 필터 적용 전/후 둘 다."""
import json, os
H = 3_600_000
D = "cache_1h_all"
MAJ = ["ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT"]
def load(s):
    r = json.load(open(os.path.join(D, s + ".json")))
    return {x[0]: x[4] for x in r}
btc = load("BTCUSDT"); maj = {s: load(s) for s in MAJ}
def ret(c, T, h):
    a, b = c.get(T - H), c.get(T - H - h * H)
    return (a / b - 1) * 100 if a and b else None
def fwd(c, t0, t1):
    a = c.get(t0 - H); b = c.get(t1 - H)
    return (b / a - 1) * 100 if a and b else None
def basket(fn):
    v = [fn(c) for c in maj.values()]; v = [x for x in v if x is not None]
    return sum(v) / len(v) if v else None
d = json.load(open("pump_sl_trades_2026_12_04.json", encoding="utf-8"))
mid = (d["t0"] + d["t1"]) / 2
F511 = {"4H": (0.30, 0.0), "1h": (0.30, 0.12), "1d": (0.30, 0.0)}
def keep(fam, x):
    dip, drop = F511[fam]
    if x["side"] == "LONG" and x["f"]["dip"] > dip * 100: return False
    if x["side"] == "SHORT" and drop and x["f"]["dd_pk"] < drop * 100: return False
    return True
rows = []
for fam, tr in d["fams"].items():
    for x in tr:
        T = x["t"]
        rows.append({"fam": fam, "side": x["side"], "roi": x["roi"], "why": x["why"], "half": "앞" if T < mid else "뒤",
                     "f511": keep(fam, x),
                     "b24": ret(btc, T, 24), "b72": ret(btc, T, 72), "b7d": ret(btc, T, 168),
                     "m24": basket(lambda c: ret(c, T, 24)), "m72": basket(lambda c: ret(c, T, 72)), "m7d": basket(lambda c: ret(c, T, 168)),
                     "bh": fwd(btc, T, x["out"]), "mh": basket(lambda c: fwd(c, T, x["out"]))})
def band(v, cut):
    if v is None: return "?"
    return "하락" if v < -cut else ("상승" if v > cut else "횡보")
def tab(title, key, cut, filt):
    print(f"\n### {title} (±{cut}%)  " + ("Fix511 적용" if filt else "필터 전"))
    for side in ("SHORT", "LONG"):
        for fam in ("4H", "1h", "1d"):
            out = []
            for b in ("하락", "횡보", "상승"):
                r = [x for x in rows if x["fam"] == fam and x["side"] == side and (x["f511"] or not filt) and band(x[key], cut) == b]
                if r:
                    s = sum(x["roi"] for x in r)
                    out.append(f"{b} n{len(r)} 손절{sum(x['why']=='SL' for x in r)} {s:+.0f}(건당{s/len(r):+.1f})")
                else:
                    out.append(f"{b} -")
            print(f"  {side:5} {fam:2} | " + " | ".join(out))
for filt in (False, True):
    tab("BTC 7일", "b7d", 5, filt)
    tab("주요5 7일", "m7d", 7, filt)
    tab("BTC 24h", "b24", 2, filt)
tab("[참고·필터 불가] 보유 중 BTC", "bh", 3, True)
tab("[참고·필터 불가] 보유 중 주요5", "mh", 4, True)
# 반기 안정성: Fix511 적용 · BTC 7일 장세
print("\n### 반기별 (Fix511 적용 · BTC 7일 ±5%)")
for side in ("SHORT", "LONG"):
    for b in ("하락", "횡보", "상승"):
        r = [x for x in rows if x["side"] == side and x["f511"] and band(x["b7d"], 5) == b]
        a = sum(x["roi"] for x in r if x["half"] == "앞"); z = sum(x["roi"] for x in r if x["half"] == "뒤")
        print(f"  {side:5} {b} n{len(r)} 앞{a:+.0f} 뒤{z:+.0f}")
import statistics as S
print("\nBTC 7일 분포(진입 시점) 사분위:", [round(q, 1) for q in S.quantiles([x["b7d"] for x in rows if x["b7d"] is not None], n=4)])
