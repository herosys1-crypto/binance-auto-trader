"""급등 정점 — 진입 시점 BTC·메이저 시세를 따라가는 포지션 검증
(2026-12-04 사장님 「btc 7일 장세별 결과보다 진입시점 btc와 주요 메이저 시세를 따라가는 포지션으로 검증해줘」).
같은 진입 시각·같은 종목에서 방향만 바꿔 본다. 시장 방향 = 진입 직전 1h·4h·24h 수익률 부호
(BTC / 메이저 6개 평균(BTC ETH SOL BNB XRP DOGE)). 손절·익절은 방향별 원래 규칙(LONG −15%/+25% · SHORT 원래 손절가 또는 +25%/−12.5%) ·
기한 10일 · 1시간봉 판정(한 봉에 둘 다면 손절 · 갭은 시가) · 레버 2 · 수수료 0.1%p×2. 진입 전 자료만 사용."""
import json, os, sys
sys.path.insert(0, os.path.abspath(os.path.join("..", "..")))
from app.services import pump_flip as PF
H = 3_600_000
D = "cache_1h_all"
MAJ = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT"]
def raw(s): return json.load(open(os.path.join(D, s + ".json")))
mc = {s: {x[0]: x[4] for x in raw(s)} for s in MAJ}
def ret(c, T, h):
    a, b = c.get(T - H), c.get(T - H - h * H)
    return (a / b - 1) * 100 if a and b else None
def mkt(T, h, who):
    if who == "BTC": return ret(mc["BTCUSDT"], T, h)
    v = [ret(mc[s], T, h) for s in MAJ]; v = [x for x in v if x is not None]
    return sum(v) / len(v) if v else None
d = json.load(open("pump_sl_trades_2026_12_04.json", encoding="utf-8"))
mid = (d["t0"] + d["t1"]) / 2
F511 = {"4H": (30, 0), "1h": (30, 12), "1d": (30, 0)}
bars = {}
def sim(sym, T, side, sl, tp):
    if sym not in bars:
        r = raw(sym); bars[sym] = (r, {x[0]: k for k, x in enumerate(r)})
    r, idx = bars[sym]
    k = idx.get(T - H)
    if k is None: return None
    e = r[k][4]
    slp = e * (1 + sl) if side == "SHORT" else e * (1 - sl)
    tpp = e * (1 - tp) if side == "SHORT" else e * (1 + tp)
    for t, o, h, l, c, _ in r[k + 1:]:
        if side == "SHORT":
            if h >= slp: return PF.roi_pct(side, e, max(o, slp), 2)
            if l <= tpp: return PF.roi_pct(side, e, tpp, 2)
        else:
            if l <= slp: return PF.roi_pct(side, e, min(o, slp), 2)
            if h >= tpp: return PF.roi_pct(side, e, tpp, 2)
        if t + H - T >= 10 * 86_400_000: return PF.roi_pct(side, e, c, 2)
    return None
def rule(side, x):
    if side == x["side"]: return abs(x["sl"] / x["entry"] - 1), abs(x["tp"] / x["entry"] - 1)
    return (0.25, 0.125) if side == "SHORT" else (0.15, 0.25)
rows = []
for fam, tr in d["fams"].items():
    for x in tr:
        dip, drop = F511[fam]
        if (x["side"] == "LONG" and x["f"]["dip"] > dip) or (x["side"] == "SHORT" and drop and x["f"]["dd_pk"] < drop): continue
        opp = "LONG" if x["side"] == "SHORT" else "SHORT"
        ro = sim(x["sym"], x["t"], opp, *rule(opp, x))
        rows.append({"fam": fam, "side": x["side"], "half": x["t"] < mid, "own": x["roi"], "opp": ro,
                     **{f"{w}{h}": mkt(x["t"], h, w) for w in ("BTC", "MAJ") for h in (1, 4, 24)}})
def fmt(v):
    v = [y for y in v if y is not None]
    if not v: return "-"
    return f"n{len(v)} {sum(v):+.0f} 승{sum(y > 0 for y in v)}"
def halves(r, f):
    a = [f(x) for x in r if x["half"]]; b = [f(x) for x in r if not x["half"]]
    return f"앞{sum(y for y in a if y is not None):+.0f}/뒤{sum(y for y in b if y is not None):+.0f}"
for fam in ("4H", "1h", "1d"):
    print(f"\n######## {fam} (Fix511 후)  원래 전략 전체: {fmt([x['own'] for x in rows if x['fam']==fam])} "
          f"| 반대 방향으로 했다면: {fmt([x['opp'] for x in rows if x['fam']==fam])}")
    for key in ("BTC1", "BTC4", "BTC24", "MAJ1", "MAJ4", "MAJ24"):
        r = [x for x in rows if x["fam"] == fam and x[key] is not None]
        mside = lambda x: "LONG" if x[key] > 0 else "SHORT"
        follow = lambda x: x["own"] if mside(x) == x["side"] else x["opp"]
        agree = [x["own"] for x in r if mside(x) == x["side"]]
        disagree = [x["own"] for x in r if mside(x) != x["side"]]
        print(f"  {key:5} 시장 따라가기(방향=시장): {fmt([follow(x) for x in r])} {halves(r, follow)} "
              f"| 전략=시장 일치만: {fmt(agree)} | 불일치(원래대로 했을 때): {fmt(disagree)}")
