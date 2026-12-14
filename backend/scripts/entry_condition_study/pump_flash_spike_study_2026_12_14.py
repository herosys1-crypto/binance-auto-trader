"""사장님 12/14 「순간적으로 말도 안되는 50% 100% 한번에 상승하는 종목에 빠르게 대응할수 방법을 찾아줘」. 연구 전용(주문 없음 · 공개 시세만).
순간 급등 = 2시간 안(지난 1시간봉 저가 → 이번 1시간봉 고가) +50%↑. 표본 ⓐ 1번 손절(548·498·완화) 뒤 240시간 안 ⓑ 전체 종목(상장 7일 뒤 · 같은 종목 3일에 한 번 · 참고용). 1분봉 24시간 + 그 뒤 1시간봉.
진입(2배 SHORT 1,000) — 기준점(급등 전 저가)에서 +50%/+100% 를 넘은 뒤: 닿자마자 · 1분 종가가 꼭대기에서 −5/−10/−15/−20% · 15분 동안 새 꼭대기 없음 · (느린 비교) 1시간 마감 뒤.
청산: 548(−58% 확장·−60%·25% 사다리) / 꼭대기(손절 꼭대기+3%·최대 −60%·25% 사다리) / 꼭대기50(50% 사다리). 왕복 0.2% + 빠른 시장 미끄러짐 추가 0/1%.
통과 기준(결과 보기 전 · Claude가 정함): ⓑ n≥25 · 두 기간 + · 상위3 빼도 + · 부트5%≥0 · 미끄러짐 1% 에서도 + · ⓐ 합도 +.
"""
from pump_near_top_check_2026_12_14 import *
M1 = 60_000; C1 = "cache_1m_spike"; os.makedirs(C1, exist_ok=True)
def k1(s, t0):
    f = f"{C1}/{s}_{t0}.json"
    if not os.path.exists(f):
        try: z = json.load(urllib.request.urlopen(f"https://fapi.binance.com/fapi/v1/klines?symbol={s}&interval=1m&startTime={t0}&limit=1500", timeout=20))
        except Exception as e: print("  못 받음", s, str(e)[:60]); return []
        o = [[int(x[0]), *map(float, x[1:6])] for x in z]; time.sleep(.45)
        if o: json.dump(o, open(f, "w"))
        return o
    return json.load(open(f))
def spikes(s, a, z, x=1.5, gap=72):
    R = SER[s]; o = []; last = -999
    for k in range(max(1, a), min(z, len(R) - 2)):
        if k - last < gap or R[k][0] - R[k - 1][0] != H or abs(float(R[k][1]) / float(R[k - 1][4]) - 1) > .3: continue
        if float(R[k][2]) / min(float(R[k - 1][3]), float(R[k][1])) >= x: o.append(k); last = k
    return o
def event(s, k):
    t0 = int(SER[s][k - 1][0]); b = k1(s, t0)
    if len(b) < 300 or abs(b[0][1] / float(SER[s][k - 1][1]) - 1) > .02: return None
    lo = 1e18; i0 = None                                       # 기준점 = 지금까지 최저(2시간 안) · 뒤를 보지 않는다
    for i, x in enumerate(b[:121]):
        if x[2] >= lo * 1.5: i0 = i; break
        lo = min(lo, x[3])
    return (b, lo, i0) if i0 is not None else None
def enter(b, lo, i0, how, lv):
    pk = 0.; pi = i0; arm = False
    for i in range(i0, min(len(b) - 30, i0 + 720)):
        if b[i][2] > pk: pk, pi = b[i][2], i
        if pk >= lo * lv: arm = True
        if not arm: continue
        if how == "닿자마자": return i + 1, pk
        if how[0] == "−" and b[i][4] <= pk * (1 - int(how[1:-1]) / 100): return i + 1, pk
        if how == "15분 새 꼭대기 없음" and i - pi >= 15: return i + 1, pk
        if how == "1시간 마감 뒤" and (b[i][0] + M1) % H == 0: return i + 1, pk
    return None
def tr(s, b, i, pk, ex, slip):
    key = f"{s}#{b[i][0]}"; last = b[-1][0] + M1; nx = next((IDX[s][t] for t in (last // H * H + H, last // H * H + 2 * H) if t in IDX[s]), None)
    e0 = b[i][1]; e = e0 * (1 - slip)
    SER[key] = [[b[i][0], e, *b[i][2:]]] + b[i + 1:] + (SER[s][nx:nx + 1400] if nx else []); PER[key] = []
    sl = min(60., max(6., (pk * 1.03 / e - 1) * 200)) if ex != "548" else 60.
    if ex == "꼭대기50": CF.TP_LADDER = tuple(x + 25 for x in LAD)
    try: x = run(key, 0, lev=2, sl=sl, add=58. if ex == "548" else None)
    finally: CF.TP_LADDER = LAD; SER.pop(key)
    return {**x, "sym": s, "dist": e0 / pk - 1}
HOW = ("닿자마자", "−5%", "−10%", "−15%", "−20%", "15분 새 꼭대기 없음", "1시간 마감 뒤")
if __name__ == "__main__":
    G = groups(); A = {}
    for g, J in G.items():
        for s, j, r in J:
            for k in spikes(s, j, j + 240): A.setdefault((s, k), g)
    nst = len({(s, j) for J in G.values() for s, j, r in J}); hit = len({(s, j) for J in G.values() for s, j, r in J if spikes(s, j, j + 240)})
    print(f"ⓐ 1번 손절 {nst}건 중 10일 안 순간 +50%↑ 가 나온 것 {hit}건 · 548 손절만 {sum(bool(spikes(s,j,j+240)) for s,j,r in G['㉠'])}/{len(G['㉠'])} · 급등 {len(A)}번")
    base = [s for s in list(SER) if "@" not in s]; B = [(s, k) for s in base for k in spikes(s, 168, len(SER[s]))]; print("ⓑ 전체 종목", len(base), "· 급등", len(B), flush=True)
    EV = {"ⓐ": [(s, k, event(s, k)) for s, k in A], "ⓑ": [(s, k, event(s, k)) for s, k in B]}; EV = {g: [x for x in v if x[2]] for g, v in EV.items()}; print({g: len(v) for g, v in EV.items()}, flush=True)
    for g, v in EV.items():
        P = []
        for s, k, (b, lo, i0) in v:
            w = b[i0:i0 + 1380]; m = max(range(len(w)), key=lambda i: w[i][2]); pk = w[m][2]
            f = lambda n: w[min(len(w) - 1, m + n)][4] / pk - 1
            P.append((pk / lo - 1, m, f(5), f(15), f(60), f(240), min(x[3] for x in w[m:]) / pk - 1, max(x[2] / x[1] - 1 for x in b[:i0 + m + 1])))
        md = lambda i: Q.median(x[i] for x in P)
        print(f"{g} {len(P)}건 중앙: 바닥→꼭대기 {md(0):+.0%} · +50% 뒤 꼭대기까지 {md(1):.0f}분(15분 안 {sum(x[1]<=15 for x in P)/len(P):.0%} · 60분 안 {sum(x[1]<=60 for x in P)/len(P):.0%}) · 꼭대기 5분 뒤 {md(2):+.0%} 15분 {md(3):+.0%} 1시간 {md(4):+.0%} 4시간 {md(5):+.0%} · 24시간 안 최저 {md(6):+.0%} · 제일 큰 1분봉 {md(7):+.0%} · +100%↑ {sum(x[0]>=1 for x in P)}건")
    R = {}; Di = {}
    for g, v in EV.items():
        for lv in (1.5, 2.0):
            for how in HOW:
                E = [(s, b, *z) for s, k, (b, lo, i0) in v if (z := enter(b, lo, i0, how, lv))]; Di[g, lv, how] = Q.median(b[i][1] / pk - 1 for s, b, i, pk in E) if E else 0
                for ex in ("548", "꼭대기", "꼭대기50"):
                    for sp in (0., .01): R[g, lv, how, ex, sp] = st(cap([tr(s, b, i, pk, ex, sp) for s, b, i, pk in E], 3))
    ks = [k[1:4] for k in R if k[0] == "ⓑ" and k[4] == 0.]
    def good(k):
        z, y, a = R["ⓑ", *k, 0.], R["ⓑ", *k, .01], R["ⓐ", *k, 0.]; return z["n"] >= 25 and z["sa"] > 0 and z["sb"] > 0 and sum(sorted(z["p"])[:-3]) > 0 and boot(z["p"])[0] >= 0 and y["sum"] > 0 and a["sum"] > 0
    print(f"\n## {len(ks)}칸 · 통과 {sum(good(k) for k in ks)}")
    for k in sorted(ks, key=lambda k: -R["ⓑ", *k, .01]["sum"]):
        z, y, a, a1 = R["ⓑ", *k, 0.], R["ⓑ", *k, .01], R["ⓐ", *k, 0.], R["ⓐ", *k, .01]
        print(f"{'★' if good(k) else ' '} +{(k[0]-1)*100:3.0f}% {k[1]:11s} {k[2]:5s} 진입 꼭대기{Di['ⓑ',k[0],k[1]]:+.0%} | ⓑ {z['n']:3d}건 승{z['win']:3.0f}(본전{z['be']:3.0f}) {z['sum']:+6.0f} 앞{z['sa']:+6.0f} 최근{z['sb']:+6.0f} 상위3뺌{sum(sorted(z['p'])[:-3]):+6.0f} 부트{boot(z['p'])[0] if z['p'] else 0:+6.0f} 낙폭{z['dd']:+6.0f} · 미끄럼1% {y['sum']:+6.0f} | ⓐ {a['n']:2d}건 승{a['win']:3.0f} {a['sum']:+6.0f} (1% {a1['sum']:+6.0f})")
