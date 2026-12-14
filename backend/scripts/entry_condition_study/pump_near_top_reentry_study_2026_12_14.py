"""사장님 12/14 「1번이 손절된 뒤 꼭대기에 더 가까운 곳에서 다시 SHORT 하는 조건을 분석해줘」. 연구 전용(주문 없음 · 공개 시세만).
표본 = 1번 실패: ㉠ 548 방식 손절 · ㉡ 498 방식(신호 즉시·2배·−50%) 손절 · ㉢ 완화 신호에만 있는 498 손절(표본 밖). 손절 다음 시간부터 240시간, 15분봉 마감마다 판정 → 다음 15분봉 시가 SHORT(2배·1,000).
꺾임 조건 9(아래 T) × 손절가보다 더 오름 0·20·50% × 청산 5:
  548 = −58% 확장·합친 −60%·25% 사다리 / 꼭대기 = 손절을 꼭대기+3%(최대 −60%) · 확장 없음 · 25% 사다리 / 꼭대기50 = 같은 손절 · 50% 사다리 / 꼭대기×3 = 손절되면 새 조건에서 최대 3번 / 30 = −30%·25% 사다리
통과 기준(결과 보기 전 · Claude가 정함 — 앞 연구와 같음): ㉡ n≥25 · 합 + · 앞 18개월/최근 6개월 둘 다 + · 상위3 빼도 + · 부트5%≥0, 그리고 ㉠·㉢ 합도 +. 비교 = 같은 손절 뒤 아무 때나(무작위 20번 평균).
"""
import json, os, random, time, urllib.request, statistics as Q
from pump_fail_reentry_study_2026_12_14 import *
from pump_confirm_indicator_study_2026_12_14 import ind, bear
M15 = 900_000; CD = "cache_15m_fail"; os.makedirs(CD, exist_ok=True)
def k15(s, t0):
    f = f"{CD}/{s}_{t0}.json"
    if not os.path.exists(f):
        a, o = t0 - 500 * M15, []
        for _ in range(2):
            try: z = json.load(urllib.request.urlopen(f"https://fapi.binance.com/fapi/v1/klines?symbol={s}&interval=15m&startTime={a}&limit=1000", timeout=20))
            except Exception as e: print("  못 받음", s, str(e)[:60]); z = []
            o += [[int(x[0]), *map(float, x[1:6])] for x in z]; time.sleep(.3)
            if len(z) < 1000: break
            a = o[-1][0] + M15
        if o: json.dump(o, open(f, "w"))
        return o
    return json.load(open(f))
def ema(x, n):
    a = 2 / (n + 1); o = [x[0]]
    for v in x[1:]: o.append(o[-1] + a * (v - o[-1]))
    return o
def build(s, j, ref):
    """15분봉마다 (다음 봉 위치, 꼭대기, 종가, 조건 dict)"""
    t0 = int(SER[s][j][0]); b = [x for x in k15(s, t0) if x[0] < t0 + 240 * H]
    i0 = next((i for i, x in enumerate(b) if x[0] >= t0), None)
    if i0 is None or i0 < 100 or len(b) - i0 < 40: return None
    if abs(b[i0][1] / float(SER[s][j][1]) - 1) > .02: print("  가격 다름", s); return None
    I = ind(b); h1 = [x for x in (b[i:i + 4] for i in range(next(i for i, x in enumerate(b) if x[0] % H == 0), len(b) - 3, 4))]
    hb = [[z[0][0], z[0][1], max(x[2] for x in z), min(x[3] for x in z), z[3][4], sum(x[5] for x in z)] for z in h1]
    hi = ind(hb); e20 = ema([x[4] for x in hb], 20); hp = {x[0] + H: n for n, x in enumerate(hb)}
    pk, pt, lo, rb = ref, t0, ref, 0.; prh = None; out = []; rmax = 0.; armed = None
    for i in range(i0, len(b) - 1):
        t, o, h, l, c, v = b[i]
        if h > pk: pk, pt, lo, rb, rmax = h, t, l, 0., 0.
        if l < lo: lo, rb = l, 0.
        rb = max(rb, h) if h < pk else 0.
        rr = [I[x][0] for x in range(max(0, i - 96), i + 1) if I[x]]; r80 = max(rr or [0]) >= 80
        z = I[i]; b15 = bool(z) and sum(bear(z)) == 4; n = hp.get((t + M15) // H * H); top = {}; onh = (t + M15) % H == 0
        top["15분 지표 4개 약세"] = b15
        top["15분 RSI 80 뒤 4개 약세"] = b15 and r80
        top["재도전 실패 + 15분 약세"] = b15 and lo <= pk * .92 and rb >= lo + .5 * (pk - lo)
        if n is not None and n > 80:
            V = [x[5] for x in hb[n - 12:n + 1]]; base = sum(x[5] for x in hb[n - 84:n - 12]) / 72; H1 = hb[n]; rng = H1[2] - H1[3]
            top["거래량 4배 폭발 뒤 반토막"] = onh and max(V) >= 4 * base and H1[5] <= .5 * max(V) and H1[4] <= pk * .95
            top["거래량 폭발 감소 + 15분 약세"] = b15 and max(V) >= 4 * base and H1[5] <= .5 * max(V)
            top["1시간 새 꼭대기 긴 윗꼬리"] = onh and H1[2] >= pk * .9999 and rng >= .08 * H1[3] and H1[4] < H1[1] and H1[4] <= H1[3] + rng / 3
            hh = [x for x in range(max(35, n - 48), n + 1) if hi[x]]; m = max(hh, key=lambda x: hb[x][2]) if hh else n
            pr = [x for x in hh if x <= m - 4]; w = max(pr, key=lambda x: hb[x][2]) if pr else None
            top["RSI 다이버전스 뒤 음봉"] = onh and w is not None and n - m <= 12 and hi[m][0] <= hi[w][0] - 5 and H1[4] < H1[1] and hb[m][2] >= pk * .9999
            top["1시간 종가 20평균 아래"] = onh and H1[4] < e20[n]
        top["꼭대기에서 −10%"] = c <= pk * .9
        out.append((i + 1, pk, c, top))
    return b, out
T = ["15분 지표 4개 약세", "15분 RSI 80 뒤 4개 약세", "재도전 실패 + 15분 약세", "거래량 4배 폭발 뒤 반토막", "거래량 폭발 감소 + 15분 약세", "1시간 새 꼭대기 긴 윗꼬리", "RSI 다이버전스 뒤 음봉", "1시간 종가 20평균 아래", "꼭대기에서 −10%"]
UPS = (0., .2, .5); EX = ("548", "꼭대기", "꼭대기50", "꼭대기×3", "30")
def trade(s, b, i, pk, ex):
    t = b[i][0]; h = t // H * H; part = [x for x in b[i:i + 4] if x[0] < h + H]; nx = IDX[s].get(h + H)
    if nx is None: return None
    key = f"{s}@{t}"; e = part[0][1]
    if key not in SER: SER[key] = [[h, e, max(x[2] for x in part), min(x[3] for x in part), part[-1][4], 0.]] + SER[s][nx:nx + 1500]; PER[key] = []
    sl = min(60., max(6., (pk * 1.03 / e - 1) * 200)) if ex.startswith("꼭대기") else 30. if ex == "30" else 60.
    if ex == "꼭대기50": CF.TP_LADDER = tuple(x + 25 for x in LAD)
    try: x = run(key, 0, lev=2, sl=sl, add=58. if ex == "548" else None)
    finally: CF.TP_LADDER = LAD
    return {**x, "sym": s, "dist": b[i][1] / pk - 1, "sl": sl}
def play(s, r, B, tn, up, ex):
    b, w = B; fresh, v, free = False, [], 0
    for i, pk, c, top in w:
        ok = top.get(tn, False)
        if not ok: fresh = True
        elif fresh and b[i][0] >= free and pk >= r * (1 + up):
            x = trade(s, b, i, pk, ex)
            if x: v.append(x)
            if not x or ex != "꼭대기×3" or x["why"] != "손절" or len(v) == 3: break
            free, fresh = x["out"], False
    return v
if __name__ == "__main__":
    b4 = prep(C.sigs(P0)); bx = prep(C.sigs(replace(P0, rise48=1.5, rsi=75.0))); kk = {(p, s, e["T"]) for p, s, e, _ in b4}; only = [z for z in bx if (z[0], z[1], z[2]["T"]) not in kk]
    G = {}
    for nm, pp, now in (("㉠", b4, 0), ("㉡", b4, 1), ("㉢", only, 1)):
        o = {}
        for s, q in entries(pp, okf(-9, None, 0) if now else okf(-9, "둘다", 4)):
            x = run(s, q, lev=2, sl=50.) if now else run(s, q, lev=2, add=58.); e = float(SER[s][q][1])
            if x["why"] != "손절": continue
            j = IDX[s][x["out"] - H] + 1; ref = e * 1.25 if now else (1.5 / (1 / e + .5 / (e * 1.29)) * 1.3 if x["ad"] else e * 1.3)
            if j < len(SER[s]): o.setdefault((s, j), ref)
        G[nm] = [(s, j, r, B) for (s, j), r in o.items() if (B := build(s, j, r))]; print(nm, "손절", len(o), "→ 15분봉 있음", len(G[nm]), flush=True)
    print("\n## 조건이 잡는 자리 (㉡ 첫 신호 · 10일 꼭대기 대비) — 진짜 꼭대기 뒤에 나왔나")
    for tn in T:
        D_, after, n = [], 0, 0
        for s, j, r, (b, w) in G["㉡"]:
            f = False; tp = max(b[len(b) - len(w) - 1:], key=lambda x: x[2])
            for i, pk, c, top in w:
                ok = top.get(tn, False)
                if not ok: f = True
                elif f: n += 1; D_.append(c / pk - 1); after += b[i][0] > tp[0]; break
        print(f"  {tn:20s} {n:2d}건 그때까지의 꼭대기 대비 중앙 {Q.median(D_) if D_ else 0:+.0%} · 진짜 꼭대기 뒤였던 비율 {after/max(1,n):.0%}")
    R = {}
    for tn in T:
        for up in UPS:
            for ex in EX:
                for g, J in G.items(): R[tn, up, ex, g] = st(cap([x for s, j, r, B in J for x in play(s, r, B, tn, up, ex)], 3))
    rnd = random.Random(7); print("\n## 무작위(손절 뒤 아무 때나) 20번 평균 ㉠/㉡/㉢")
    for ex in ("548", "꼭대기", "꼭대기50", "30"):
        S_ = {g: Q.mean(sum(x["p"] for s, j, r, (b, w) in J for x in [trade(s, b, *rnd.choice(w[:-8])[:2], ex)] if x) for _ in range(20)) for g, J in G.items()}; print("  ", ex, {g: round(v) for g, v in S_.items()})
    def good(k):
        z = R[*k, "㉡"]; return z["n"] >= 25 and z["sa"] > 0 and z["sb"] > 0 and sum(sorted(z["p"])[:-3]) > 0 and boot(z["p"])[0] >= 0 and R[*k, "㉠"]["sum"] > 0 and R[*k, "㉢"]["sum"] > 0
    K = sorted({k[:3] for k in R}, key=lambda k: -R[*k, "㉡"]["sum"]); print(f"\n## {len(K)}칸 · 통과 {sum(good(k) for k in K)} · 세 표본 모두 + {sum(all(R[*k, g]['sum'] > 0 for g in G) for k in K)}")
    ln = lambda k: (lambda z, y, x: f"{'★' if good(k) else ' '} {k[0]:18s} +{k[1]*100:2.0f}% {k[2]:6s}| ㉡ {z['n']:2d}건 승{z['win']:3.0f}(본전{z['be']:3.0f}) {z['sum']:+6.0f} 앞{z['sa']:+6.0f} 최근{z['sb']:+6.0f} 상위3뺌{sum(sorted(z['p'])[:-3]):+6.0f} 부트{boot(z['p'])[0] if z['p'] else 0:+6.0f} 낙폭{z['dd']:+6.0f} | ㉠ {y['n']:2d}건 승{y['win']:3.0f} {y['sum']:+6.0f} | ㉢ {x['n']:2d}건 승{x['win']:3.0f} {x['sum']:+6.0f}")(R[*k, "㉡"], R[*k, "㉠"], R[*k, "㉢"])
    for k in K[:25]: print(ln(k))
    print("\n## 세 표본 모두 + 인 칸")
    for k in K:
        if all(R[*k, g]["sum"] > 0 for g in G): print(ln(k))
    print("\n## 548 방식 손절 뒤 — 더 오름 0% · 조건마다 다섯 청산 합")
    for tn in T: print(f"  {tn:20s}", {ex: f"{R[tn, 0., ex, '㉠']['n']}건 {R[tn, 0., ex, '㉠']['sum']:+.0f}" for ex in EX})
