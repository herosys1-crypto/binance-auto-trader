"""급등 정점 4H(Fix 498·501) 손절 사례 차트 해부 — 진입·손절·그 뒤 10일 (2026-12-14 사장님 지시). 연구 전용 · 주문 없음."""
import datetime as D, json, os, sys
import pump_after_stop_entry_study_2026_12_14 as X
from pump_after_stop_entry_study_2026_12_14 import A, M, PF, H, S
kst = lambda t: D.datetime.utcfromtimestamp(t / 1000 + 32400).strftime("%y-%m-%d %H:%M")


def cases(dirs=(("old", "cache_1h_old"), ("new", "cache_1h_all"))):
    out, p = [], PF.Params()
    for per, d in dirs:
        for s, rows in X.load(d).items():
            b = PF.indicators(M.agg(rows, 4, 0)); ix = {r[0]: k for k, r in enumerate(rows)}; busy = 0
            for en in A.entries(s, b, [PF.is_peak_signal(b, i, p) for i in range(len(b))], p, False):
                if en["T"] not in ix or en["T"] < busy: continue
                r = S.sim(rows, ix[en["T"]], en, "now")
                if r["why"] == "OPEN": continue
                busy = r["out"]
                j0, j1 = ix[en["T"]], ix.get(r["out"], len(rows)); sg = 1 if en["side"] == "LONG" else -1
                e, sl = en["e"], en["sl"]; post = rows[j1:j1 + 240]; ent = rows[j0:j1]
                c = dict(per=per, sym=s, side=en["side"], T=en["T"], e=e, sl=sl, out=r["out"], why=r["why"], pnl=round(r["pnl"]), f=en["f"], hrs=len(ent),
                         fav=round(max((y[3] if sg > 0 else -y[4 - 1 + 0]) for y in ent) if 0 else (max(y[2] for y in ent) / e - 1) * 100 if sg > 0 else (1 - min(y[3] for y in ent) / e) * 100, 1))
                i4 = next((k for k, x in enumerate(b) if x["t"] + 4 * H == en["T"]), None)
                if i4: c["vol_x"] = None
                w = [y[5] for y in rows[max(0, j0 - 168):j0]]; c["vol_last6"] = round(sum(y[5] for y in rows[max(0, j1 - 6):j1]) / 6 / (sum(w) / max(1, len(w))), 2)
                if post:
                    hi = max(post, key=lambda y: y[2]); lo = min(post, key=lambda y: y[3])
                    c.update(n_post=len(post), up=round((hi[2] / sl - 1) * 100, 1), up_h=(hi[0] - r["out"]) // H, dn=round((lo[3] / sl - 1) * 100, 1), dn_h=(lo[0] - r["out"]) // H)
                    for h in (4, 12, 24, 72, 240):
                        if len(post) >= h: c[f"c{h}"] = round((post[h - 1][4] / sl - 1) * 100, 1)
                    back = next((k for k, y in enumerate(post) if (y[3] <= e if sg < 0 else y[2] >= e)), None); c["back_e_h"] = back
                    tp = e * (1 + sg * .125); c["tp_h"] = next((k for k, y in enumerate(post) if (y[3] <= tp if sg < 0 else y[2] >= tp)), None)
                out.append(c)
    return out


if __name__ == "__main__":
    dirs = (("new", "cache_1h_all"),) if "new" in sys.argv else (("old", "cache_1h_old"), ("new", "cache_1h_all"))
    cs = cases(dirs); json.dump(cs, open(os.path.join(X.HERE, "pump_fail_cases_2026_12_14.json"), "w"))
    for c in sorted((c for c in cs if c["why"] == "SL"), key=lambda c: (c["side"], c["T"])):
        print(c["per"], c["side"], c["sym"], "진입", kst(c["T"]), c["e"], "손절", kst(c["out"]), f"{c['sl']:.5g}", f"{c['hrs']}h", "최대유리", c["fav"], c["pnl"], "거래량x", c["vol_last6"],
              "| 뒤 최고", c.get("up"), f"({c.get('up_h')}h)", "최저", c.get("dn"), f"({c.get('dn_h')}h)", "종가4/12/24/72/240", [c.get(f"c{h}") for h in (4, 12, 24, 72, 240)], "진입가복귀", c.get("back_e_h"), "익절자리", c.get("tp_h"), c["f"])
