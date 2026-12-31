"""「급등(2배) → 급락 30% → 저점에서 +30% 반등에 LONG · 최고 종가에서 −20% 추적」 뒤늦은 확인 (2026-12-31).
고르기에서는 뽑히지 않았고(2021~23 −1.6%) 확인 구간만 통과한 칸이다. ① 몇 건이 다 벌었나 ② 안 쓴 자료(2026-12-05~31) 를 본다. 주문 없음 · 연구 전용."""
import json, os, sys, time, urllib.request
import numpy as np
from concurrent.futures import ThreadPoolExecutor
import pump_crash_pump_study_2026_12_31 as Z, last_peak_study_2026_12_31 as X
R = json.load(open(os.path.join(os.environ["OUTDIR"], "pcp.json")))
for nm, D in (("OBV 전체", 99), ("OBV 버팀", .25)):
    for lab, a, b in (("21~23", 0, Z.S1), ("24~26", Z.S1, 9e9)):
        r = np.sort([x[6] for x in R if x[0] == "E1" and x[1] == .3 and x[4] == "X1" and x[3] < D and a <= x[5] < b])[::-1]; print(f"{nm} {lab} {len(r)}건 평균 {r.mean()*100:+.1f}% · 가장 번 5건 빼면 {r[5:].mean()*100:+.1f}% · 10건 빼면 {r[10:].mean()*100:+.1f}% · 최고 {r[0]*100:+.0f}%")
g = lambda p: json.load(urllib.request.urlopen("https://fapi.binance.com" + p, timeout=20))
S = [s["symbol"] for s in g("/fapi/v1/exchangeInfo")["symbols"] if s["status"] == "TRADING" and s["contractType"] == "PERPETUAL" and s["quoteAsset"] == "USDT" and s.get("underlyingType", "COIN") == "COIN"]
def k(s):
    time.sleep(.25)
    try: return s, g(f"/fapi/v1/klines?symbol={s}&interval=4h&limit=230")
    except Exception: return s, None
with ThreadPoolExecutor(5) as ex: K = {s: v for s, v in ex.map(k, S) if v and len(v) > 200}
F = {}
def bars4(j, t0): a = np.array([[float(b[i]) for i in (1, 2, 3, 4, 7)] for b in K[S2[j]][:-1]]); return (*a.T, np.ones(len(a), bool))
def fund(s):
    if s not in F: v = g(f"/fapi/v1/fundingRate?symbol={s}&limit=500"); F[s] = (np.array([x["fundingTime"] // 3600000 for x in v]), np.array([float(x["fundingRate"]) for x in v]))
    return F[s]
X.bars4, X.fund = bars4, fund; S2 = sorted(K); Z.S2 = 9e9; out = []
for j, s in enumerate(S2): out += Z.job((j, s, K[s][0][0] // 1000))
print("새 자료 종목", len(S2)); new = 1796428800
for z, x in (("E1", "X1"), ("E1", "X2"), ("E2", "X1"), ("F1", "Y1"), ("F1", "Y2"), ("F2", "Y2")):
    for on, a, b in (("전체", -9, 99), ("버팀", -9, .25), ("무너짐", .5, 99)):
        w = [r for r in out if r[0] == z and r[1] == .3 and r[4] == x and r[5] >= new and a <= r[3] < b]; r = np.array([q[6] for q in w])
        if len(r): print(f"{z} {x} OBV{on}: {len(r)}건 승률 {(r>0).mean()*100:.0f}% 평균 {r.mean()*100:+.1f}% 중앙 {np.median(r)*100:+.1f}% " + (" ".join(f"{q[7][:-4]}{q[6]*100:+.0f}" for q in sorted(w, key=lambda q: -q[6])[:4]) + " … " + " ".join(f"{q[7][:-4]}{q[6]*100:+.0f}" for q in sorted(w, key=lambda q: q[6])[:3])))
