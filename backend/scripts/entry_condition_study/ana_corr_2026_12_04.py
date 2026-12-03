"""급등 정점 — 비트코인·메이저 코인과의 관계(상관·베타)와 「관련 메이저 방향 따라 진입」 검증
(2026-12-04 사장님 「비트코인과 메이저 코인의 움직임과 이들 코인과의 관계를 확인하고 관련 메어저코인이 움직에 따라 같이 롱과숏으로 진입하는것도 고려해서 검증해봐」).
진입 직전 7일(168개 1시간 수익률)로 종목과 BTC·메이저 5개의 상관을 재고, 가장 상관 높은 메이저 = 「관련 메이저」.
검증: ① 상관 높음/낮음별 성적 ② 관련 메이저(또는 BTC) 직전 24h·72h 방향과 같은 쪽 진입만 / 반대만 ③ 보유 중 관련 메이저 움직임(참고).
미래 값 없음(진입 전 자료만) · Fix 511 필터 적용 후 기준(전도 함께)."""
import json, os, statistics as S
H = 3_600_000
D = "cache_1h_all"
MAJ = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT"]
def load(s):
    p = os.path.join(D, s + ".json")
    return {x[0]: x[4] for x in json.load(open(p))} if os.path.exists(p) else {}
maj = {s: load(s) for s in MAJ}
d = json.load(open("pump_sl_trades_2026_12_04.json", encoding="utf-8"))
mid = (d["t0"] + d["t1"]) / 2
cache = {}
def rets(c, T, n=168):
    out = []
    for k in range(n, 0, -1):
        a, b = c.get(T - (k + 1) * H), c.get(T - k * H)
        out.append(None if not a or not b else b / a - 1)
    return out
def corr(a, b):
    p = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
    if len(p) < 48: return None, None
    xs, ys = zip(*p)
    mx, my = S.mean(xs), S.mean(ys)
    sx = sum((x - mx) ** 2 for x in xs) ** .5; sy = sum((y - my) ** 2 for y in ys) ** .5
    if not sx or not sy: return None, None
    cv = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    return cv / sx / sy, cv / sy ** 2
def ret(c, T, h):
    a, b = c.get(T - H), c.get(T - H - h * H)
    return (a / b - 1) * 100 if a and b else None
def fwd(c, t0, t1):
    a, b = c.get(t0 - H), c.get(t1 - H)
    return (b / a - 1) * 100 if a and b else None
F511 = {"4H": (30, 0), "1h": (30, 12), "1d": (30, 0)}
rows = []
for fam, tr in d["fams"].items():
    for x in tr:
        if x["sym"] in MAJ: continue
        if x["sym"] not in cache: cache[x["sym"]] = load(x["sym"])
        c, T = cache[x["sym"]], x["t"]
        r0 = rets(c, T)
        cs = {}
        for m in MAJ:
            k, beta = corr(r0, rets(maj[m], T))
            if k is not None: cs[m] = (k, beta)
        if not cs: continue
        rel = max(cs, key=lambda m: cs[m][0])
        dip, drop = F511[fam]
        keep = not ((x["side"] == "LONG" and x["f"]["dip"] > dip) or (x["side"] == "SHORT" and drop and x["f"]["dd_pk"] < drop))
        rows.append({"fam": fam, "side": x["side"], "roi": x["roi"], "why": x["why"], "half": T < mid, "keep": keep,
                     "rel": rel, "rc": cs[rel][0], "beta": cs[rel][1], "bc": cs.get("BTCUSDT", (None,))[0],
                     "rel24": ret(maj[rel], T, 24), "rel72": ret(maj[rel], T, 72),
                     "btc24": ret(maj["BTCUSDT"], T, 24), "btc72": ret(maj["BTCUSDT"], T, 72),
                     "relh": fwd(maj[rel], T, x["out"]), "coinh": fwd(c, T, x["out"])})
def line(r):
    if not r: return "-"
    s = sum(x["roi"] for x in r); a = sum(x["roi"] for x in r if x["half"]); b = s - a
    return f"n{len(r)} 손절{sum(x['why']=='SL' for x in r)} {s:+.0f}(건당{s/len(r):+.1f} · 앞{a:+.0f}/뒤{b:+.0f})"
def show(title, groups, filt=True):
    print(f"\n### {title}" + (" [Fix511 후]" if filt else " [필터 전]"))
    for side in ("SHORT", "LONG"):
        for fam in ("4H", "1h", "1d"):
            base = [x for x in rows if x["fam"] == fam and x["side"] == side and (x["keep"] or not filt)]
            print(f"  {side:5} {fam:2} 전체 {line(base)}")
            for name, fn in groups:
                print(f"        {name:22} {line([x for x in base if fn(x)])}")
print("관련 메이저 분포:", {m: sum(x["rel"] == m for x in rows) for m in MAJ})
print("BTC 상관 사분위:", [round(q, 2) for q in S.quantiles([x["bc"] for x in rows if x["bc"] is not None], n=4)],
      " 관련 메이저 상관 사분위:", [round(q, 2) for q in S.quantiles([x["rc"] for x in rows], n=4)])
print("베타 사분위:", [round(q, 2) for q in S.quantiles([x["beta"] for x in rows], n=4)])
hi = S.median([x["rc"] for x in rows])
show("① 관련 메이저와 상관 높음/낮음 (중앙값 %.2f)" % hi, [("상관 높음", lambda x: x["rc"] >= hi), ("상관 낮음", lambda x: x["rc"] < hi)])
def same(key, cut=0):
    def f(x):
        v = x[key]
        return v is not None and ((x["side"] == "LONG" and v > cut) or (x["side"] == "SHORT" and v < -cut))
    return f
def opp(key, cut=0):
    def f(x):
        v = x[key]
        return v is not None and ((x["side"] == "LONG" and v < -cut) or (x["side"] == "SHORT" and v > cut))
    return f
show("② 관련 메이저 직전 방향과 같이/반대로", [
    ("관련 24h 같은 방향", same("rel24")), ("관련 24h 반대", opp("rel24")),
    ("관련 72h 같은 방향", same("rel72")), ("관련 72h 반대", opp("rel72")),
    ("BTC 24h 같은 방향", same("btc24")), ("BTC 72h 같은 방향", same("btc72")),
    ("관련 72h 반대 >2%", opp("rel72", 2)), ("BTC 72h 반대 >2%", opp("btc72", 2))])
show("② 같은 표 (필터 전)", [("관련 72h 같은 방향", same("rel72")), ("관련 72h 반대", opp("rel72")),
                            ("BTC 72h 같은 방향", same("btc72")), ("BTC 72h 반대", opp("btc72"))], filt=False)
show("③ [참고·미래] 보유 중 관련 메이저가 같은 방향/반대", [("보유중 같은 방향", same("relh")), ("보유중 반대", opp("relh"))])

print("\n### ④ 메이저도 같이 진입(같은 방향·같은 보유 기간·레버 2·수수료 0.2%p) — 관련 메이저 / BTC [Fix511 후]")
btc = maj["BTCUSDT"]
def co(x, mv):
    if mv is None: return None
    return (mv if x["side"] == "LONG" else -mv) * 2 - 0.2
for side in ("SHORT", "LONG"):
    for fam in ("4H", "1h", "1d"):
        r = [x for x in rows if x["fam"] == fam and x["side"] == side and x["keep"]]
        a = [co(x, x["relh"]) for x in r]; a = [v for v in a if v is not None]
        print(f"  {side:5} {fam:2} 본 거래 {sum(x['roi'] for x in r):+.0f} | 관련 메이저 같이 n{len(a)} {sum(a):+.1f} 승{sum(v>0 for v in a)}")
print("\n### ⑤ LONG 은 BTC 72h ≥ 0 일 때만 [Fix511 후] — 나머지")
for fam in ("4H", "1h", "1d"):
    r = [x for x in rows if x["fam"] == fam and x["side"] == "LONG" and x["keep"]]
    print(f"  {fam} 통과 {line([x for x in r if (x['btc72'] or 0) >= 0])} | 걸러짐 {line([x for x in r if (x['btc72'] or 0) < 0])}")
