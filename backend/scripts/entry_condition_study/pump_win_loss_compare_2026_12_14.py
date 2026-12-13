"""급등 정점 4H — 이긴 거래와 진 거래는 무엇이 다른가 · 첫 진입을 어디서 하면 되나 (2026-12-14 사장님). 연구 전용 · 주문 없음.
① 검산: 청산을 그림자식(익절 −12.5% 한 번·10일)으로 바꿔도 앞 기간이 나쁜가 · 봉 마감가와 다음 시가 차이
② 진입 전에 알 수 있는 특징별 성적(old/new 부호가 같은 것만 의미)  ③ 진입 뒤 불리하게 간 폭  ④ 첫 진입 자리 바꾸기
"""
import json, os, statistics as Q
import pump_after_stop_entry_study_2026_12_14 as X
from pump_after_stop_entry_study_2026_12_14 import A, M, PF, H, S
P = PF.Params(); tr = []; chk = []
for per, d in (("old", "cache_1h_old"), ("new", "cache_1h_all")):
    data = X.load(d); btc = {r[0]: r[4] for r in data.get("BTCUSDT", [])}
    for s, rows in data.items():
        b = PF.indicators(M.agg(rows, 4, 0)); ix = {r[0]: k for k, r in enumerate(rows)}; busy = 0
        for en in A.entries(s, b, [PF.is_peak_signal(b, i, P) for i in range(len(b))], P, False):
            j = ix.get(en["T"])
            if j is None or en["T"] < busy or en["side"] != "SHORT": continue
            r = S.sim(rows, j, en, "now")
            if r["why"] == "OPEN": continue
            busy = r["out"]; e = en["e"]; T = en["T"]; i = next(k for k, x in enumerate(b) if x["t"] + 4 * H == T)
            chk.append(abs(rows[j][1] / e - 1))
            sh = A.run_path(rows, ix, en, "none", 0, "tp_avg", P.hold_ms)
            v = [y[5] for y in rows[:j]]; z = dict(per=per, sym=s, T=T, pnl=r["pnl"], sh=sh["pnl"] * 10 if sh else 0, why=r["why"])
            z["고점대비하락%"] = en["f"]["dd_pk"]; z["RSI6"] = en["f"]["rsi"]; z["48h상승배수"] = en["f"]["rise"]; z["신호뒤봉수"] = en["f"]["bars"]
            z["손절폭%"] = en["f"]["sl_pct"]; z["볼밴폭"] = en["f"]["bbw"]
            z["마지막4H등락%"] = (b[i]["c"] / b[i]["o"] - 1) * 100
            z["볼밴중심대비%"] = (e / b[i]["mb"] - 1) * 100
            z["거래대금6h/7일"] = sum(v[-6:]) / 6 / (sum(v[-168:]) / len(v[-168:]))
            z["24h거래대금$M"] = sum(v[-24:]) / 1e6
            z["30일저점대비배수"] = e / min(y[3] for y in rows[max(0, j - 720):j]); z["상장일수"] = j / 24
            if T in btc and T - 168 * H in btc: z["BTC7일%"] = (btc[T] / btc[T - 168 * H] - 1) * 100; z["BTC24h%"] = (btc[T] / btc[T - 24 * H] - 1) * 100
            # 진입 뒤 정리 전까지 최대 불리
            w = [y for y in rows[j:ix.get(r["out"], len(rows))]]; z["mae"] = (max(y[2] for y in w) / e - 1) * 100
            # 첫 진입 자리 바꾸기
            alt = {}
            def put(n, q, px, lim=False):
                if q is None or q >= len(rows): return
                e2 = {"side": "SHORT", "e": px, "sl": px * 1.25}
                alt[n] = round(S.sim([rows[q]] if lim and rows[q][2] >= e2["sl"] else rows, 0 if lim and rows[q][2] >= e2["sl"] else q + (1 if lim else 0), e2, "now")["pnl"])
            win = range(j, min(len(rows) - 1, j + 120))
            put("바로(손절25%)", j, e)
            for g in (10, 20, 30, 50):
                q = next((k for k in win if rows[k][2] >= e * (1 + g / 100)), None)
                if q is not None: put(f"+{g}% 오르면", q, max(rows[q][1], e * (1 + g / 100)), True)
            for g in (5, 10):
                q = next((k for k in win if rows[k][4] <= e * (1 - g / 100)), None)
                if q is not None: put(f"-{g}% 내리면", q + 1, rows[q + 1][1])
            z["alt"] = alt; tr.append(z)
print("진입 종가 vs 다음 시가 차이 중앙/최대 %", round(Q.median(chk) * 100, 3), round(max(chk) * 100, 2))
for per in ("old", "new"):
    v = [z for z in tr if z["per"] == per]; print(per, len(v), "실주문 청산 합", round(sum(z["pnl"] for z in v)), "| 그림자 청산(익절 한 번) 합", round(sum(z["sh"] for z in v)), "승률", round(100 * sum(z["sh"] > 0 for z in v) / len(v)))
print("\n② 특징 · 낮은 쪽/높은 쪽(전체 중앙값 기준) 건당")
for k in ("고점대비하락%", "RSI6", "48h상승배수", "신호뒤봉수", "손절폭%", "볼밴폭", "마지막4H등락%", "볼밴중심대비%", "거래대금6h/7일", "24h거래대금$M", "30일저점대비배수", "상장일수", "BTC7일%", "BTC24h%"):
    vv = [z for z in tr if z.get(k) is not None]; m = Q.median(z[k] for z in vv); o = []
    for per in ("old", "new"):
        for hi in (0, 1):
            w = [z["pnl"] for z in vv if z["per"] == per and (z[k] > m) == bool(hi)]; o.append(f"{len(w):3d}건 {sum(w)/max(1,len(w)):+5.0f} 승{100*sum(y>0 for y in w)/max(1,len(w)):3.0f}%")
    print(f"{k:12s} 중앙 {m:8.2f} | old 낮 {o[0]} · 높 {o[1]} | new 낮 {o[2]} · 높 {o[3]}")
print("\n③ 진입 뒤 최대 불리(가격%)")
for per in ("old", "new"):
    for nm, f in (("이김", lambda z: z["pnl"] > 0), ("짐", lambda z: z["pnl"] <= 0)):
        w = sorted(z["mae"] for z in tr if z["per"] == per and f(z)); print(per, nm, len(w), "중앙", round(Q.median(w), 1), "| ≥5%", sum(x >= 5 for x in w), "≥10%", sum(x >= 10 for x in w), "≥15%", sum(x >= 15 for x in w), "≥20%", sum(x >= 20 for x in w))
print("\n④ 첫 진입 자리")
for n in ("바로(손절25%)", "+10% 오르면", "+20% 오르면", "+30% 오르면", "+50% 오르면", "-5% 내리면", "-10% 내리면"):
    o = []
    for per in ("old", "new"):
        w = [z["alt"][n] for z in tr if z["per"] == per and n in z["alt"]]; o.append(f"{per} {len(w):3d}건 합{sum(w):+6d} 건당{sum(w)/max(1,len(w)):+5.0f} 승{100*sum(y>0 for y in w)/max(1,len(w)):3.0f}%")
    print(f"{n:12s}", " | ".join(o))
json.dump(tr, open(os.path.join(X.HERE, "pump_win_loss_compare_2026_12_14.json"), "w"), ensure_ascii=False)
