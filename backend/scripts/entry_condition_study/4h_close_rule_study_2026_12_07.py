"""4H 종가 분석 규칙 자동화 사전 측정 (2026-12-07 사장님 「4h 종가 분석후 수익이 지속적으로 나오는것 같은데 자동매매로 적용하면 어떻게 될까?」).
리드가 4H 마감마다 보던 기준을 규칙으로 옮겨 180일·전 종목(cache_1h_all → 4H)에 재생. 주문 없음 · 연구용.
LONG 회복 신호(봉 i 마감): 종가가 EMA20 을 아래→위로 · MACD 막대 2봉 연속 증가 · (변형) 거래대금 ≥ 20봉 평균 · 일봉 하락 추세(종가 < 일봉 EMA50 근사 = 4H EMA300)
SHORT 이탈 신호: 거울.
청산: 다음 봉부터 — 손절 = 4H 종가가 EMA20 반대편 마감(종가 체결) 또는 장중 −SL% · 익절 +TP% · 기한 N봉. 수수료 0.1% 왕복. 레버리지 1(가격 %).
기준선 = 같은 종목·같은 청산 규칙으로 모든 봉에서 진입(무조건) — 규칙이 무작위보다 나은지 본다.
"""
import json, os, glob, statistics as st
H = 3_600_000
D = os.path.dirname(os.path.abspath(__file__))
def ema(xs, n):
    k = 2 / (n + 1); e = None; o = []
    for v in xs:
        e = v if e is None else e + k * (v - e); o.append(e)
    return o
def to4h(rows):
    out, cur = [], None
    for t, o, h, l, c, v in rows:
        b = t - t % (4 * H)
        if cur is None or cur["t"] != b:
            if cur and cur["n"] == 4: out.append(cur)
            cur = {"t": b, "o": o, "h": h, "l": l, "c": c, "qv": v * c, "n": 1}
        else:
            cur["h"] = max(cur["h"], h); cur["l"] = min(cur["l"], l); cur["c"] = c; cur["qv"] += v * c; cur["n"] += 1
    return out
def run(b, i, side, sl, tp, hold, e20):
    e = b[i]["c"]
    for j in range(i + 1, min(len(b), i + 1 + hold)):
        x = b[j]
        if side == "L":
            if x["l"] <= e * (1 - sl): return -sl * 100 - .1, b[j]["t"]
            if x["h"] >= e * (1 + tp): return tp * 100 - .1, b[j]["t"]
            if x["c"] < e20[j]: return (x["c"] / e - 1) * 100 - .1, b[j]["t"]
        else:
            if x["h"] >= e * (1 + sl): return -sl * 100 - .1, b[j]["t"]
            if x["l"] <= e * (1 - tp): return tp * 100 - .1, b[j]["t"]
            if x["c"] > e20[j]: return (1 - x["c"] / e) * 100 - .1, b[j]["t"]
    j = min(len(b) - 1, i + hold)
    if j <= i: return None
    r = (b[j]["c"] / e - 1) * 100 if side == "L" else (1 - b[j]["c"] / e) * 100
    return r - .1, b[j]["t"]
SL, TP, HOLD = 0.10, 0.15, 12
V = {k: [] for k in ("L_base", "L_A", "L_B", "L_C", "S_base", "S_A", "S_B", "S_C")}
files = sorted(glob.glob(os.path.join(D, "cache_1h_all", "*.json")))
t_all = []
for f in files:
    rows = json.load(open(f))
    if len(rows) < 1500: continue
    b = to4h(rows)
    if len(b) < 320: continue
    c = [x["c"] for x in b]
    e20, e300 = ema(c, 20), ema(c, 300)
    m = [a - z for a, z in zip(ema(c, 12), ema(c, 26))]; s9 = ema(m, 9); h = [a - z for a, z in zip(m, s9)]
    sym = os.path.basename(f)[:-5]
    busy = {"L": -1, "S": -1}
    for i in range(300, len(b) - 1):
        avgv = sum(x["qv"] for x in b[i - 20:i]) / 20
        vol = b[i]["qv"] >= avgv
        for side in ("L", "S"):
            up = side == "L"
            cross = (c[i] > e20[i] and c[i - 1] <= e20[i - 1]) if up else (c[i] < e20[i] and c[i - 1] >= e20[i - 1])
            mom = (h[i] > h[i - 1] > h[i - 2]) if up else (h[i] < h[i - 1] < h[i - 2])
            trend = (c[i] < e300[i]) if up else (c[i] > e300[i])
            if i % 6 == 0:                                   # 기준선은 하루 1번 표본(겹침 줄이기)
                r = run(b, i, side, SL, TP, HOLD, e20)
                if r: V[side + "_base"].append((b[i]["t"], r[0], sym))
            if i <= busy[side] or not (cross and mom): continue
            r = run(b, i, side, SL, TP, HOLD, e20)
            if not r: continue
            busy[side] = next((j for j in range(i, len(b)) if b[j]["t"] >= r[1]), len(b))
            V[side + "_A"].append((b[i]["t"], r[0], sym))
            if vol: V[side + "_B"].append((b[i]["t"], r[0], sym))
            if vol and trend: V[side + "_C"].append((b[i]["t"], r[0], sym))
            t_all.append(b[i]["t"])
mid = (min(t_all) + max(t_all)) // 2
res = {}
for k, v in V.items():
    if not v: continue
    rs = [x[1] for x in v]
    a = [x[1] for x in v if x[0] < mid]; z = [x[1] for x in v if x[0] >= mid]
    res[k] = {"n": len(v), "mean": round(st.mean(rs), 3), "median": round(st.median(rs), 3), "win": round(sum(r > 0 for r in rs) / len(rs) * 100, 1),
              "first_mean": round(st.mean(a), 3) if a else None, "second_mean": round(st.mean(z), 3) if z else None}
    print(f"{k:7} n {len(v):6} 평균 {res[k]['mean']:+.2f}% 중앙 {res[k]['median']:+.2f}% 승 {res[k]['win']}% | 앞반 {res[k]['first_mean']:+.2f} 뒷반 {res[k]['second_mean']:+.2f}")
json.dump({"params": {"sl": SL, "tp": TP, "hold": HOLD}, "res": res}, open(os.path.join(D, "4h_close_rule_result_2026_12_07.json"), "w"), ensure_ascii=False, indent=1)
