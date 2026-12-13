"""손절 사례 차트 화면(HTML) 만들기 — pump_fail_cases_2026_12_14.json + 1시간봉 → 4시간봉 캔들. 사용: python … <출력.html> <머리말.json>"""
import json, os, sys
import pump_after_stop_entry_study_2026_12_14 as X
from pump_fail_charts_2026_12_14 import kst
H4 = 4 * X.H
cs = [c for c in json.load(open(os.path.join(X.HERE, "pump_fail_cases_2026_12_14.json"))) if c["why"] == "SL"]
out = []
for c in sorted(cs, key=lambda c: -c["T"]):
    rows = json.load(open(os.path.join(X.HERE, "cache_1h_old" if c["per"] == "old" else "cache_1h_all", c["sym"] + ".json")))
    b = [x for x in X.M.agg(rows, 4, 0) if c["T"] - 36 * H4 <= x["t"] <= c["out"] + 60 * H4]
    g = lambda v: float(f"{v:.5g}")
    out.append(dict(s=c["sym"], d=c["side"], p=c["per"], T=c["T"], o=c["out"], e=g(c["e"]), sl=g(c["sl"]), h=c["hrs"], pnl=c["pnl"], fav=c["fav"], up=c.get("up"), uh=c.get("up_h"), dn=c.get("dn"), dh=c.get("dn_h"),
                    te=kst(c["T"]), to=kst(c["out"]), k=[[x["t"], g(x["o"]), g(x["h"]), g(x["l"]), g(x["c"])] for x in b]))
head = json.load(open(sys.argv[2], encoding="utf-8"))
T = open(os.path.join(os.path.dirname(sys.argv[2]), "page_tpl.html"), encoding="utf-8").read()
T = T.replace("__DATA__", json.dumps(out, separators=(",", ":")))
for k, v in head.items(): T = T.replace(f"__{k}__", v)
open(sys.argv[1], "w", encoding="utf-8").write(T); print(len(out), len(T))
