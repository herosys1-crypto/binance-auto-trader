"""사장님 12/14 「1번 fix 498.548 … 실패할때 손절후 어디까지 올라갔다가 떨어지는지 보조지표와 같이 분석해서 다시 fix 498.548 로직과 같은 방식으로 포지션진입하는 조건을 찾을려고」.
연구 전용(주문 없음). 실패 = ㉠ 548 방식(지표 8개 약세 진입·2배·확장·합친 −60%) 손절 ㉡ 498 방식(신호 즉시 진입·2배·−50%) 손절. 각각 4H·완화 신호.
손절 뒤 240시간 안 첫 조건 충족 봉의 다음 시가 SHORT → 청산은 548 그대로(2배 · −58% 에서 500 확장 · 합친 −60% · TP1 25% 사다리). 마감된 봉만 사용. 한 번만.
통과 기준(결과 보기 전 · Claude가 정함): ㉡ 4H 손절 n≥25 합 + · 두 기간 + · 상위3 빼도 + · 부트5%≥0, 그리고 ㉠ 4H·㉡ 완화전용 합도 +.
"""
import datetime as D, statistics as Q
from pump_reshort_after_stop_study_2026_12_14 import *
f_t = lambda t: D.datetime.fromtimestamp(t / 1000, D.timezone.utc).strftime("%y-%m-%d %H")
def F(s, t):
    """t 시각에 마감된 (1h 지표, 4h 지표, 직전 4h 지표)"""
    for p, a, b in PER[s]:
        if a <= t - H <= b and t - H in IX[p][s]:
            f1, f4 = feats(p, s); k = t // (4 * H) * 4 * H; return f1[IX[p][s][t - H]], f4.get(k), f4.get(k - 4 * H)
    return None, None, None
nb = lambda z: sum(bear(z) or ())
def walk(s, j, ref, W=240):
    """손절 뒤 봉마다 상태 — (k, 지금까지 꼭대기, 종가, 1h약세, 4h약세, 손절 뒤 4h RSI 최고, 1h RSI 최고, 4h MACD 꺾임)"""
    rows = SER[s]; pk = ref; r4 = r1 = 0.; out = []
    for k in range(j, min(len(rows) - 1, j + W)):
        h, c, t = float(rows[k][2]), float(rows[k][4]), int(rows[k][0]) + H; pk = max(pk, h); a, b, b0 = F(s, t)
        if a: r1 = max(r1, a[0] or 0)
        if b: r4 = max(r4, b[0] or 0)
        out.append((k, pk, c, nb(a), nb(b), r4, r1, bool(b and b0 and b[1] < b0[1])))
    return out
COND = {"지표 8개 모두 약세": lambda x, o: x[3] == 4 and x[4] == 4, "1h 4개 모두 약세": lambda x, o: x[3] == 4, "1h 4개 + 4h 2개↑": lambda x, o: x[3] == 4 and x[4] >= 2,
        "1h 4개 + 4h MACD 꺾임": lambda x, o: x[3] == 4 and x[7], "4h RSI 80 찍고 1h 4개": lambda x, o: x[5] >= 80 and x[3] == 4, "4h RSI 80 찍고 8개": lambda x, o: x[5] >= 80 and x[3] + x[4] == 8}
RISE, DROP = (0., .2, .5), (0., .1, .2)
def pick(W, ref, cond, up, dr):
    fresh = False
    for x in W:
        ok = cond(x, None)
        if not ok: fresh = True
        elif fresh and x[1] >= ref * (1 + up) and x[2] <= x[1] * (1 - dr): return x[0] + 1
    return None
if __name__ == "__main__":
    b4 = prep(C.sigs(P0)); bx = prep(C.sigs(replace(P0, rise48=1.5, rsi=75.0))); kk = {(p, s, e["T"]) for p, s, e, _ in b4}; only = [z for z in bx if (z[0], z[1], z[2]["T"]) not in kk]
    G = {}
    for nm, pp, now in (("㉠ 548 4H", b4, 0), ("㉠ 548 완화전용", only, 0), ("㉡ 498 4H", b4, 1), ("㉡ 498 완화전용", only, 1)):
        o = {}; E = entries(pp, okf(-9, None, 0) if now else okf(-9, "둘다", 4))
        for s, q in E:
            x = run(s, q, lev=2, sl=50.) if now else run(s, q, lev=2, add=58.); e = float(SER[s][q][1])
            if x["why"] != "손절": continue
            j = IDX[s][x["out"] - H] + 1; ref = e * 1.25 if now else (1.5 / (1 / e + .5 / (e * 1.29)) * 1.3 if x["ad"] else e * 1.3)
            if j < len(SER[s]): o.setdefault((s, j), (ref, e))
        G[nm] = [(s, j, r, e, walk(s, j, r)) for (s, j), (r, e) in o.items()]; print(nm, "거래", len(E), "손절", len(o))
    print("\n## 실패 해부 — 손절 뒤 10일: 꼭대기(손절가 대비)·걸린 시간·꼭대기 때 지표·그 뒤 10일 낙폭·꼭대기 전 「8개 약세」 헛신호")
    for nm in ("㉠ 548 4H", "㉡ 498 4H"):
        A = []
        for s, j, r, e, w in sorted(G[nm], key=lambda z: SER[z[0]][z[1]][0]):
            R = SER[s]; k = max(range(j, min(len(R), j + 240)), key=lambda z: float(R[z][2])); pk = max(r, float(R[k][2])); a, b, b0 = F(s, int(R[k][0]) + H)
            lo = min(float(x[3]) for x in R[k:k + 240]); f8 = sum(1 for i in range(1, len(w)) if w[i][0] < k and w[i][3] + w[i][4] == 8 and w[i - 1][3] + w[i - 1][4] < 8)
            n8 = next((x for x in w if x[0] > k and x[3] + x[4] == 8), None); A.append((pk / r - 1, k - j, b[0] if b else None, a[0] if a else None, lo / pk - 1, f8, n8[2] / pk - 1 if n8 else None))
            if nm[0] == "㉠": print(f"  {s[:-4]:10s} {f_t(R[j][0])} 꼭대기 {pk/r-1:+5.0%} {k-j:3d}h RSI 1h {a[0] if a else 0:3.0f}·4h {b[0] if b else 0:3.0f} CCI4h {b[3] if b else 0:4.0f} OBV4h {'↑' if b and b[2]>0 else '↓'} MACD4h {'늘어남' if b and b0 and b[1]>=b0[1] else '꺾임'} → 낙폭 {lo/pk-1:+.0%} · 헛신호 {f8} · 8개약세는 꼭대기에서 {('%+.0f%%' % (100*(n8[2]/pk-1))) if n8 else '없음'}")
        m = lambda i: Q.median([x[i] for x in A if x[i] is not None])
        print(f"  {nm} {len(A)}건 중앙: 더 오름 {m(0):+.0%} · {m(1):.0f}시간 · 4h RSI {m(2):.0f} · 1h RSI {m(3):.0f} · 낙폭 {m(4):+.0%} · 8개약세 자리 {m(6):+.0%} | 더 오름 20%↑ {sum(x[0]>=.2 for x in A)} · 50%↑ {sum(x[0]>=.5 for x in A)} · 100%↑ {sum(x[0]>=1 for x in A)} · 낙폭 30%↑ {sum(x[4]<=-.3 for x in A)} · 꼭대기 전 헛신호 있음 {sum(x[5]>0 for x in A)}")
    print("\n## 재진입 (548 방식 청산) — 조건 6 × 더 오름 3 × 꼭대기에서 내려옴 3 = 54칸"); R = {}
    for cn, cf in COND.items():
        for up in RISE:
            for dr in DROP:
                for g, J in G.items():
                    v = []
                    for s, j, r, e, w in J:
                        q = pick(w, r, cf, up, dr)
                        if q: v.append({**run(s, q, lev=2, add=58.), "sym": s})
                    R[cn, up, dr, g] = st(cap(v, 3))
    def good(k):
        z = R[*k, "㉡ 498 4H"]; return z["n"] >= 25 and z["sa"] > 0 and z["sb"] > 0 and sum(sorted(z["p"])[:-3]) > 0 and boot(z["p"])[0] >= 0 and R[*k, "㉠ 548 4H"]["sum"] > 0 and R[*k, "㉡ 498 완화전용"]["sum"] > 0
    K = sorted({k[:3] for k in R}, key=lambda k: -R[*k, "㉡ 498 4H"]["sum"])
    for k in K:
        z = R[*k, "㉡ 498 4H"]; y = R[*k, "㉠ 548 4H"]; x = R[*k, "㉡ 498 완화전용"]; t = R[*k, "㉠ 548 완화전용"]
        print(f"{'★' if good(k) else ' '} {k[0]:20s} +{k[1]*100:2.0f}% −{k[2]*100:2.0f}% | 498손절 {z['n']:2d}건 승{z['win']:3.0f}% {z['sum']:+6.0f} (앞{z['sa']:+6.0f} 최근{z['sb']:+6.0f}) 상위3뺌{sum(sorted(z['p'])[:-3]):+6.0f} 부트{boot(z['p'])[0] if z['p'] else 0:+6.0f} 낙폭{z['dd']:+6.0f} | 548손절 {y['n']:2d}건 승{y['win']:3.0f}% {y['sum']:+6.0f} | 완화 {x['n']}건 {x['sum']:+6.0f} · {t['n']}건 {t['sum']:+6.0f}")
    print("통과", sum(good(k) for k in K))
