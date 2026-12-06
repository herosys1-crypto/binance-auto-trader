"""장기 하락 뒤 급등 LONG — 3부: 코인 vs TradFi(주식 ETF·주식 토큰) 분리 집계 + SNXXUSDT 현재 상태 + 후보 재정렬.
(2026-12-07 사장님 SNXXUSDT 차트 「곧 장기 하락에서 벗어날수 있는 차트인데 분석해서 참고해줘」). 연구 전용 · 주문 없음."""
import json, os, sys, time, urllib.request
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import pump_prepump_long_study_2026_12_07 as P
import pump_prepump_weekly_4h_2026_12_07 as Q

def fetch(u):
    with urllib.request.urlopen(u, timeout=20) as r:
        return json.loads(r.read())

ex = fetch("https://fapi.binance.com/fapi/v1/exchangeInfo")
kind = {}
for s in ex["symbols"]:
    sub = s.get("underlyingSubType") or []
    tf = s.get("underlyingType") not in (None, "COIN") or any("TRADFI" in x.upper() or "TRADIFI" in x.upper() for x in sub)
    kind[s["symbol"]] = ("TradFi" if tf else "코인", s.get("underlyingType"), sub)
data = P.load_daily()
VARS = [("dd80", "vol5"), ("dd80", "vol3"), ("dd80", "obv30"), ("dd80+Wr", "vol5"), ("dd80+Wr", "obv30"), ("dd70+dry", "vol5"), ("dd80", "(바닥만)")]
out = {"groups": {}, "tradfi_symbols_in_history": []}
t0 = min(d[0][0] for d in data.values()); t1 = max(d[-1][0] for d in data.values()); mid = (t0 + t1) / 2
prep = {}
for s, d in data.items():
    I = P.ind(d); wb = Q.weekly(d); W = Q.w_ind(wb); ws = [x[0] for x in wb]; wc = {}; j = -1; fl = [None] * len(d)
    for i in range(len(d)):
        while j + 1 < len(wb) and ws[j + 1] + Q.WK <= d[i][0] + P.D:
            j += 1
        if i >= 121 and i < len(d) - 1:
            jj = j
            # 전날 기준 주봉: i-1 일 마감 때 끝난 주
            while jj >= 0 and ws[jj] + Q.WK > d[i - 1][0] + P.D:
                jj -= 1
            if jj not in wc:
                wc[jj] = Q.w_flags(wb, W, jj) if jj >= 0 else set()
            f = set(wc[jj])
            for part in ("dd70", "dd80"):
                if P.base_ok(d, I, i - 1, part): f.add(part)
            if Q._dry(I, i - 1): f.add("dry")
            for t in ("vol3", "vol5", "obv30"):
                if P.trig_ok(d, I, i, t): f.add("T:" + t)
            fl[i] = f
    prep[s] = (d, fl)
grp = {s: kind.get(s, ("상장폐지/불명",))[0] for s in prep}
out["tradfi_symbols_in_history"] = sorted(s for s, g in grp.items() if g == "TradFi")
for b, t in VARS:
    need = set(b.split("+")) | ({"T:" + t} if t != "(바닥만)" else set())
    for ename, slp, tpp, tr in (P.EXITS[3],):
        trs = {}
        for s, (d, fl) in prep.items():
            last = -10 ** 9
            for i in range(121, len(d) - 1):
                if i - last < P.COOLDOWN or not need <= fl[i]:
                    continue
                r = P.exit_sim(d, i, slp, tpp, tr)
                if not r: continue
                e_, jx, mfe, _ = r
                trs.setdefault(grp[s], []).append({"pnl": P.pnl(d[i][4], e_), "t": d[i][0], "out": d[jx][0], "mfe": mfe, "sym": s}); last = i
        for g, L in trs.items():
            st = P.stats(L, mid); out["groups"][f"{b}|{t}|{g}"] = st
            print(f"{b:9s}|{t:8s}|{g:8s} n{st['n']:4d} 합{st['합계']:+7.0f} 건당{st['건당']:+6.2f} 승{st['승률']} 낙폭{st['낙폭']:+.0f} 앞{st['앞']:+.0f} 뒤{st['뒤']:+.0f} 연도{st['연도']}", flush=True)
print("history TradFi", len(out["tradfi_symbols_in_history"]), out["tradfi_symbols_in_history"][:20])
print("exchangeInfo TradFi total", sum(1 for v in kind.values() if v[0] == "TradFi"))
# SNXX
def kl(sym, iv, lim):
    k = fetch(f"https://fapi.binance.com/fapi/v1/klines?symbol={sym}&interval={iv}&limit={lim}")
    return [[int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[7])] for r in k]
sx = {}
try:
    d = kl("SNXXUSDT", "1d", 400)[:-1]; wb = kl("SNXXUSDT", "1w", 99)[:-1]; I = P.ind(d); i = len(d) - 1
    hi_all = max(x[2] for x in d)
    sx = {"종류": kind.get("SNXXUSDT"), "일봉수": len(d), "주봉수": len(wb), "마지막일": time.strftime("%Y-%m-%d", time.gmtime(d[i][0] / 1000)),
          "종가": d[i][4], "상장후최고": hi_all, "최고대비낙폭%": round(100 * (1 - d[i][4] / hi_all), 1),
          "120일고점대비낙폭%": round(100 * (1 - d[i][4] / I["hi120"][i]), 1) if I["hi120"][i] else None,
          "최저": min(x[3] for x in d), "최저대비%": round(100 * (d[i][4] / min(x[3] for x in d) - 1), 1),
          "바닥(오늘마감)": [b for b in P.BASES[1:] if P.base_ok(d, I, i, b)] + (["dry"] if Q._dry(I, i) else []),
          "주봉": sorted(Q.w_flags(wb, Q.w_ind(wb), len(wb) - 1)) if len(wb) >= 31 else f"주봉 {len(wb)}개 — 30주 미만이라 판정 불가",
          "오늘방아쇠": [t for t in P.TRIGS if P.trig_ok(d, I, i, t)],
          "볼밴상단": round(I["up"][i], 4), "볼밴하단": round(I["dn"][i], 4), "볼밴폭%": round(100 * I["bbw"][i], 1),
          "20일고점": max(x[2] for x in d[i - 19:i + 1]),
          "거래대금20/90": round((sum(I["v"][i - 19:i + 1]) / 20) / (sum(I["v"][i - 89:i + 1]) / 90), 2) if i >= 89 else None,
          "vol5 필요 거래대금": round(5 * sum(I["v"][i - 19:i + 1]) / 20, 0)}
except Exception as e:  # noqa: BLE001
    sx = {"err": str(e)}
out["SNXX"] = sx; print("SNXX", json.dumps(sx, ensure_ascii=False))
# 후보 재정렬
cands = json.load(open(os.path.join(HERE, "pump_prepump_candidates_2026_12_07.json"), encoding="utf-8"))
for c in cands:
    c["종류"] = kind.get(c["sym"], ("?",))[0]
out["cands_kind"] = {k: sum(1 for c in cands if c["종류"] == k) for k in ("코인", "TradFi", "?")}
json.dump(cands, open(os.path.join(HERE, "pump_prepump_candidates_2026_12_07.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
json.dump(out, open(os.path.join(HERE, "pump_prepump_tradfi_2026_12_07.json"), "w", encoding="utf-8"), ensure_ascii=False, default=str)
print(out["cands_kind"])
