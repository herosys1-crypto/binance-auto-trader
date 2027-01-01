"""Fix 608 계좌 모듈(services/horizon_team.py)이 연구(horizon_team_study)와 같은 모습을 내는지 대조 + 90일 구간마다의 수익 범위(중간 점검 때 견줄 값). 주문 없음."""
import calendar, json, os, pickle, sys, time
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path[:0] = [HERE, os.path.join(HERE, "..", "..")]
import bundle_money_plan_study_2026_12_31 as G
from app.services import horizon_team as T
X = pickle.load(open(os.environ["OUTDIR"] + "/team_trades.pkl", "rb")); u = G.run(np.ones(G.N)); d0 = calendar.timegm(time.strptime(str(G.DAYS[0])[:10], "%Y-%m-%d")) // 86400
tr = [{"id": i, "group": g, "symbol": s, "side": sd, "entry_t": int(b * 1000), "entry": 1.0, "end": int(e * 1000) + (900_000 if g == "short" else 3_600_000), "roi": r * 100}
      for i, (g, (s, sd, b, e, r, _)) in enumerate((g, x) for g, k in (("short", "단기"), ("mid", "중기")) for x in X[k])]
days = {d0 + i: float(u[i]) for i in range(G.N)}; ms = lambda d: calendar.timegm(time.strptime(d, "%Y-%m-%d")) * 1000
for a, b in (("2021-07-01", "2024-01-01"), ("2024-01-01", "2026-11-16")):
    for pct in (2, 6):
        cfg = {"capital": 10000.0, "pct": pct, "slots": 10, "loss_pct": 90}; z = T.replay(tr, days, cfg, ms(a), ms(b)); c = np.array([v for _, v in z["curve"]]); dd = 1 - (c / np.maximum.accumulate(c)).min()
        print(a, b, f"{pct}% 연 {((c[-1] / c[0]) ** (365 / (len(c) - 1)) - 1) * 100:+.1f}% 낙폭(확정) {dd * 100:.1f}%", {k: round(v) for k, v in z["parts"].items()}, z["count"], "빠진 날", len(z["missing"]))
        if pct == 2: q = c[90:] / c[:-90] - 1; print("   90일 수익 하위10·중앙·상위10 %", (np.quantile(q, [.1, .5, .9]) * 100).round(1), f"손실인 90일 {np.mean(q < 0) * 100:.0f}%")
