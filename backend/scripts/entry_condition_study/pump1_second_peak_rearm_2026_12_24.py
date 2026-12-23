"""1번 신호 뒤 「두 번째 고점 SHORT + 익절 뒤 재진입 대기」 (2026-12-24 사장님 「두 번째 고점 SHORT + 재진입 대기 시험해줘」 — SKYAIUSDT 12/23).
12/17 D-222(30일 ×1.8 뒤 2차 급등)와 다른 점: 출발이 1번 정점 신호이고, 전고점은 넘었는데 RSI6 는 낮아진(약세 다이버전스) 봉만 · 익절하면 10일 쿨다운 없이 다음 고점을 기다린다.
연구 전용 — 주문 없음 · 키 없음. 숫자는 모두 Claude가 정함(결과를 보기 전에 고정).

규칙(4H 마감 봉 k · 지표 = 운영 PF.indicators):
  출발 a = 운영 is_peak_signal(쿨다운 60봉 · 앞선 급등이 있어 SHORT 가 제외된 신호도 포함). 감시 = 마지막 신호 뒤 60봉.
  전고점 = max 고가[a-3 .. k-4] · 그 뒤 저가가 전고점 ×0.90 이하로 한 번 내려왔다가 · 최근 4봉 고가 > 전고점
  다이버전스: 최근 4봉 RSI6 최고 ≤ 전고점 부근(앞 3봉~뒤 1봉) RSI6 최고 − 10 · 봉 k 음봉이고 종가 < 직전 종가
  진입: 바로(그 마감) | +7%(신호 뒤 72시간 안) · 2배 · 증거금 1,000 · 손절 25% · TP1 35·되돌림 15 (= 지금 실주문)
  재진입 대기(R): 이익으로 끝나면 청산 뒤부터 다시 60봉 감시 · 손실이면 그 급등은 끝. 대기 없음(1회): 첫 거래만.
칸 7개로 끝: S1 바로·1회 / S2 바로·R / S3 +7%·1회 / S4 +7%·R / S5 다이버전스 조건 없이 바로·R(비교) / C2 = 실주문 L0+S2 / C4 = L0+S4 (동시 3·7일 −1,500 차단기 공용)
합격(seen·unseen 둘 다): ① 단독 20건 이상 ② 단독 합 > 0 ③ 합친 칸 합 > L0 ④ 합친 칸 낙폭이 L0 보다 나쁘지 않음. 「강함」 = 단독 다시뽑기 90% 하한 > 0.
인자 seen(24개월) | unseen(2023~24 + 상장폐지) | sky(SKYAI 사례가 잡히는지만 확인)."""
import os, sys, json, urllib.request
_d = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, _d)
MODE = sys.argv[1]
if MODE == "sky": sys.argv[1] = "seen"
_src = open(os.path.join(_d, "pump1_live_exact_2026_12_23.py"), encoding="utf-8").read().split("\nsigs, tmin, tmax")[0].replace('MODE = sys.argv[1] if len(sys.argv) > 1 else "seen"', "")
exec(compile(_src, "live", "exec"))
B4 = 4 * H


def hunt(rows, div, wait7, rearm):
    if len(rows) < 240:
        return []
    b = PF.indicators(M.agg(rows, 4, 0)); ix = {int(r[0]): q for q, r in enumerate(rows)}
    n = len(b); out = []; last = -99
    for a in range(45, n):
        if a - last < 60 or not PF.is_peak_signal(b, a, P0):
            continue
        last = a; k = a + 4; end = a + 60; start = a - 3
        while k < n and k <= end:
            s = fire(b, start, k, div)
            j = ix.get(int(b[k]["t"]) + B4) if s else None
            if j is None:
                k += 1; continue
            D = dicts(rows[j:j + 24 * 70])
            if len(D) < 30:
                break
            x = (D[0]["t"], D[0]["o"], False)
            if wait7:
                r = CF.find_rise(D[0]["t"], b[k]["c"], D, 0.07, 72)
                if not isinstance(r, tuple):
                    k += 1; continue
                x = (r[0], r[1], True)
            r = run(D, *x, sl=0.25, cfg=T35)
            p = r["roi"] * M0 / 100; o = r["closed_ts"] or r["last_ts"]
            out.append({"p": p, "T": x[0], "out": o, "sig": int(b[k]["t"]), "why": r["why"] or "보유", "px": x[1]})
            if p <= 0 or not rearm:
                break
            while k < n and b[k]["t"] + B4 <= o:
                k += 1
            end = k + 60
    return out


def fire(b, start, k, div):
    if any(b[q]["t"] - b[q - 1]["t"] != B4 for q in range(max(start, 1), k + 1)):
        return False
    if not (b[k]["c"] < b[k]["o"] and b[k]["c"] < b[k - 1]["c"]):
        return False
    pk = max(range(start, k - 3), key=lambda q: b[q]["h"]); ref = b[pk]["h"]
    if max(b[q]["h"] for q in range(k - 3, k + 1)) <= ref or min(b[q]["l"] for q in range(pk + 1, k + 1)) > ref * 0.90:
        return False
    if min(b[q]["l"] for q in range(pk + 1, max(q for q in range(k - 3, k + 1) if b[q]["h"] > ref) + 1)) > ref * 0.90:
        return False      # 되돌림은 새 고점보다 먼저 와야 한다
    r1 = max(b[q]["rsi6"] or 0 for q in range(max(0, pk - 3), pk + 2)); r2 = max(b[q]["rsi6"] or 0 for q in range(k - 3, k + 1))
    return not div or r2 <= r1 - 10


ARMS = {"S1 바로·1회": (True, False, False), "S2 바로·재대기": (True, False, True), "S3 +7%·1회": (True, True, False),
        "S4 +7%·재대기": (True, True, True), "S5 RSI조건없이·재대기": (False, False, True)}
day = lambda t: time.strftime("%Y-%m-%d %H", time.gmtime(t / 1000))   # noqa: E731
if MODE == "sky":
    rows = [[int(r[0]), *map(float, r[1:6])] for r in json.load(urllib.request.urlopen("https://fapi.binance.com/fapi/v1/klines?symbol=SKYAIUSDT&interval=1h&limit=1490", timeout=20))][:-1]
    rows = rows[next(q for q, r in enumerate(rows) if r[0] % B4 == 0):]
    for nm, a in ARMS.items():
        print(nm, [(day(x["sig"]), x["px"], round(x["p"]), x["why"]) for x in hunt(rows, *a)])
    sys.exit()

T = {nm: [] for nm in ARMS}; L0 = []
for s, rows, sig in (seen_iter() if MODE == "seen" else unseen_iter()):
    ok = lambda t: MODE == "seen" or grp(s, t) != "만들 때 쓴 시기·종목"   # noqa: E731
    for nm, a in ARMS.items():
        T[nm] += [{**x, "sym": s} for x in hunt(rows, *a) if ok(x["T"])]
    for j, e in sig:
        if not ok(int(rows[j][0])): continue
        E, ctx = entries_of(rows, j, e)
        c = E and two_arm(E, ctx[0], 0.25, None)
        if c:
            x, kw, m = c; r = run(ctx[0], *x, **kw)
            L0.append({"p": r["roi"] * m / 100, "T": x[0], "out": r["closed_ts"] or r["last_ts"], "sym": s, "why": r["why"] or "보유"})


def show(nm, v):
    v, stop = live_cap(v); p = [x["p"] for x in v]
    if not p:
        print(nm, "0건"); return
    c = pk = dd = 0; yr = {}
    for x in sorted(v, key=lambda y: y["out"]):
        c += x["p"]; pk = max(pk, c); dd = min(dd, c - pk)
    for x in v: yr[day(x["T"])[:4]] = yr.get(day(x["T"])[:4], 0) + x["p"]
    lo, hi = boot(p); top = sum(sorted(p)[-3:])
    print(f"{nm:22s} {len(p):4d}건 승{100*sum(q > 0 for q in p)/len(p):5.1f}% 합{sum(p):+8,.0f} 건당{np.mean(p):+7.1f} 최악{min(p):+6.0f} 낙폭{dd:+8,.0f} 상위3뺀{sum(p)-top:+8,.0f} 차단{stop:3d} 90%[{lo:+,.0f},{hi:+,.0f}] "
          + " ".join(f"{k}:{q:+,.0f}" for k, q in sorted(yr.items())), flush=True)


print("####", MODE)
for nm in ARMS: show(nm, T[nm])
show("L0 지금 실주문", L0)
show("C2 L0+S2", L0 + T["S2 바로·재대기"])
show("C4 L0+S4", L0 + T["S4 +7%·재대기"])
