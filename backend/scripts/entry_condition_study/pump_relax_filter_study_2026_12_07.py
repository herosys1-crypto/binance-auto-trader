"""급등 정점 4시간봉 완화(4hx: rise48 1.5 · RSI 75 · 폭 0.8 · LONG dip≤30%) — 손실을 수익으로 바꾸는 조건 찾기
(2026-12-07 사장님 「급등 정점 SHORT 돌파 LONG 4시간 FIX 498.501 조건을 완화해서 진입하는 경우 손실이 발생하는 것을 수익을
전환할수 있는 조건이 있는지 조건을 찾아줘」). 연구 전용 · 판정 무변경.

1차 진입·청산 = pump_add_study_2026_12_07.py 와 같은 재생(운영 판정 부품 · 1시간봉 청산 · 증거금 100 · 레버 2 · 체결당 0.1%).
진입 특징은 모두 진입 4H 봉 마감에 알 수 있는 값(미래 없음). 후보 규칙은 「남기는」 필터로 보고
  · 두 반기 모두 나아지고 · 이웃 문턱에서도 같은 방향(단조) 일 때만 후보 · 버린 건 n < 10 이면 과적합 경고.
청산 변형(SHORT 손절 버퍼·시간 손절·부분 익절)은 같은 진입 집합에 경로를 다시 돌려 비교.
"""
import glob
import json
import os
import sys
from dataclasses import replace

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pump_add_study_2026_12_07 as A  # noqa: E402
from pump_add_study_2026_12_07 import PF, M, H  # noqa: E402

TF = 4 * H
RELAX_KW = {"rise48": 1.5, "rsi": 75.0, "width": 0.8}


def entries_f(sym, b, sig, p, btc):
    """A.entries 와 같은 전이 + 특징 추가."""
    e3_ms, watch_ms = p.e3_window * TF, p.watch_bars * TF
    out, st = [], {"mode": "IDLE"}
    for i in range(42, len(b)):
        x = b[i]
        T = x["t"] + TF
        if st["mode"] in ("LONG", "SHORT"):
            if T < st["busy_until"]:
                continue
            st = {"mode": "IDLE", "last_sig_t": st["last_sig_t"]}
        if st["mode"] == "IDLE":
            last = st.get("last_sig_t")
            if sig[i] and (last is None or T - last >= p.cooldown_ms):
                hi7 = max(y["h"] for y in b[i - 42:i + 1])
                sx = b[i]
                st = {"mode": "WATCH", "sig_T": T, "sig_i": i, "last_sig_t": T, "hi7": hi7, "peak": hi7, "low": x["l"],
                      "prior": PF.had_prior_pump(b, i, p), "rise": b[i - 1]["c"] / b[i - 13]["c"],
                      "wick": (sx["h"] - max(sx["o"], sx["c"])) / sx["h"] * 100 if sx["h"] else 0}
            else:
                continue
        if st["mode"] == "WATCH":
            if T != st["sig_T"]:
                st["peak"] = max(st["peak"], x["h"]); st["low"] = min(st["low"], x["l"])
            side = None
            if T != st["sig_T"] and x["c"] > st["hi7"]:
                if 1 - st["low"] / st["hi7"] <= A.LONG_MAX_DIP:
                    side = "LONG"
                else:
                    st = {"mode": "IDLE", "last_sig_t": st["last_sig_t"]}
                    continue
            elif not st["prior"] and T - st["sig_T"] <= e3_ms and PF.is_e3(b, i):
                side = "SHORT"
            if side:
                e = x["c"]
                if side == "LONG":
                    sl, tp = e * (1 - p.long_sl), e * (1 + p.long_tp)
                else:
                    sl, tp = min(st["peak"] * (1 + p.short_peak_buf), e * (1 + p.short_max_sl)), e * (1 - p.short_tp)
                turn = sum(y["c"] * y.get("v", 0) for y in b[max(0, i - 5):i + 1])
                f = {"bars": i - st["sig_i"], "rise": round(st["rise"], 2), "rsi": round(x["rsi6"] or 0),
                     "bbw": round((x["up"] - x["dn"]) / x["mb"], 2) if x["mb"] else None, "prior": st["prior"],
                     "drop": round((1 - e / st["peak"]) * 100, 1), "dip": round((1 - st["low"] / st["hi7"]) * 100, 1),
                     "brk": round((e / st["hi7"] - 1) * 100, 1), "sl_pct": round(abs(sl / e - 1) * 100, 1),
                     "hist_rel": round(x["hist"] / e * 100, 2) if x.get("hist") is not None else None,
                     "wick": round(st["wick"], 1), "turn24": round(turn / 1e6, 2),
                     "btc24": btc(T, 24), "btc72": btc(T, 72),
                     "pos": round((e - x["dn"]) / (x["up"] - x["dn"]), 2) if x["up"] > x["dn"] else None}
                out.append({"sym": sym, "side": side, "T": T, "e": e, "sl": sl, "tp": tp, "peak": st["peak"], "f": f})
                st = {"mode": side, "last_sig_t": st["last_sig_t"], "busy_until": T + p.hold_ms}
                continue
            if T - st["sig_T"] >= watch_ms:
                st = {"mode": "IDLE", "last_sig_t": st["last_sig_t"]}
    return out


def path_variant(rows, idx, en, hold_ms, *, sl=None, time_stop_h=None, partial=None):
    """청산 변형: sl 덮어쓰기 · time_stop_h 시간 뒤 손실이면 종가 청산 · partial=(비율, 가격배수) 절반 익절."""
    side = en["side"]; e = en["e"]; sgn = 1 if side == "LONG" else -1
    s_l = sl if sl is not None else en["sl"]; tp = en["tp"]
    j = idx.get(en["T"])
    if j is None:
        return None
    rem, real, ptp_done = 1.0, 0.0, False
    pt = None
    if partial:
        pt = e * (1 + partial[1]) if side == "LONG" else e * (1 - partial[1])
    for q in range(j, len(rows)):
        t, o, h, l, c, _ = rows[q]
        ex = why = None
        if side == "LONG":
            if l <= s_l: ex, why = min(o, s_l), "SL"
            elif h >= tp: ex, why = tp, "TP"
        else:
            if h >= s_l: ex, why = max(o, s_l), "SL"
            elif l <= tp: ex, why = tp, "TP"
        if ex is None and partial and not ptp_done and ((h >= pt) if side == "LONG" else (l <= pt)):
            real += partial[0] * A.UNIT * ((pt - e) / e * sgn) - partial[0] * A.UNIT * A.COST
            rem -= partial[0]; ptp_done = True
            s_l = e   # 부분 익절 뒤 손절을 본전으로
        if ex is None and time_stop_h and t + H - en["T"] >= time_stop_h * H and (c - e) * sgn < 0:
            ex, why = c, "TS"
        if ex is None and t + H - en["T"] >= hold_ms:
            ex, why = c, "EXP"
        if ex is not None:
            pnl = real + rem * A.UNIT * ((ex - e) / e * sgn) - rem * A.UNIT * A.COST - A.UNIT * A.COST
            return {"pnl": pnl, "why": why, "out": t + H}
    return None


def st(tr, mid):
    if not tr:
        return {"n": 0, "합계": 0, "승률": None, "최악": 0, "낙폭": 0, "앞": 0, "뒤": 0}
    s = sorted(tr, key=lambda x: x["out"])
    cum = pk = dd = 0.0
    for x in s:
        cum += x["pnl"]; pk = max(pk, cum); dd = min(dd, cum - pk)
    return {"n": len(tr), "합계": round(sum(x["pnl"] for x in tr), 1), "승률": round(100 * sum(x["pnl"] > 0 for x in tr) / len(tr), 1),
            "최악": round(min(x["pnl"] for x in tr), 1), "낙폭": round(dd, 1),
            "앞": round(sum(x["pnl"] for x in tr if x["T"] < mid), 1), "뒤": round(sum(x["pnl"] for x in tr if x["T"] >= mid), 1)}


FEATS = {"SHORT": ["drop", "sl_pct", "rsi", "bbw", "rise", "bars", "btc24", "btc72", "turn24", "hist_rel", "wick", "pos"],
         "LONG": ["dip", "brk", "rsi", "bbw", "rise", "bars", "btc24", "btc72", "turn24", "hist_rel", "wick", "pos", "prior"]}


def scan(tr, side, mid):
    base = st(tr, mid)
    found = []
    for k in FEATS[side]:
        if k == "prior":
            for keepv in (False, True):
                sel = [x for x in tr if x["f"]["prior"] == keepv]
                ss = st(sel, mid)
                if ss["앞"] > base["앞"] and ss["뒤"] > base["뒤"]:
                    found.append(("prior", "==", keepv, ss, len(tr) - len(sel), True))
            continue
        vals = sorted(x["f"][k] for x in tr if x["f"].get(k) is not None)
        if len(vals) < 20:
            continue
        qs = sorted({vals[int(len(vals) * q)] for q in (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)})
        for op in (">=", "<="):
            rows = []
            for q in qs:
                sel = [x for x in tr if x["f"].get(k) is None or ((x["f"][k] >= q) if op == ">=" else (x["f"][k] <= q))]
                rows.append((q, st(sel, mid), len(tr) - len(sel)))
            good = [r[1]["앞"] > base["앞"] and r[1]["뒤"] > base["뒤"] for r in rows]
            for i, (q, s, nd) in enumerate(rows):
                if not good[i] or nd == 0:
                    continue
                nb = [good[j] for j in (i - 1, i + 1) if 0 <= j < len(rows)]
                mono = all(nb) if nb else False
                found.append((k, op, q, s, nd, mono))
    return base, found


def main():
    data = {}
    for f in sorted(glob.glob(os.path.join(M.D, "*.json"))):
        rows = json.load(open(f))
        if len(rows) >= 240:
            data[os.path.basename(f)[:-5]] = rows
    t0 = min(r[0][0] for r in data.values()); t1 = max(r[-1][0] for r in data.values()) + H
    mid = (t0 + t1) / 2
    br = data["BTCUSDT"]; bi = {r[0]: k for k, r in enumerate(br)}

    def btc(T, hours):
        i, j = bi.get(T - H), bi.get(T - H - hours * H)
        return None if i is None or j is None else round((br[i][4] / br[j][4] - 1) * 100, 2)

    def agg_v(rows):
        b = M.agg(rows, 4, 0)
        vol = {}
        for r in rows:
            k = (r[0] // H // 4) * 4 * H
            vol[k] = vol.get(k, 0) + r[5]
        for x in b:
            x["v"] = vol.get(x["t"], 0)
        return PF.indicators(b)

    bars = {s: agg_v(rows) for s, rows in data.items()}
    idx = {s: {r[0]: k for k, r in enumerate(rows)} for s, rows in data.items()}
    sets = {}
    for name, kw in (("live", {}), ("4hx", RELAX_KW)):
        p = replace(PF.Params(), **kw)
        ens = []
        for s, b in bars.items():
            sig = [PF.is_peak_signal(b, i, p) for i in range(len(b))]
            ens += entries_f(s, b, sig, p, btc)
        tr = []
        for en in ens:
            r = A.run_path(data[en["sym"]], idx[en["sym"]], en, "none", 0, "tp_avg", p.hold_ms)
            if r:
                tr.append({**en, **r})
        sets[name] = tr
    p = PF.Params()
    live_keys = {(x["sym"], x["side"], x["T"]) for x in sets["live"]}
    near = lambda x: any(x["sym"] == s and x["side"] == sd and abs(x["T"] - t) <= 2 * 86_400_000 for s, sd, t in live_keys)
    out = {"t0": t0, "t1": t1, "sets": {}, "rules": {}, "exits": {}}
    for side in ("SHORT", "LONG"):
        allr = [x for x in sets["4hx"] if x["side"] == side]
        added = [x for x in allr if not near(x)]
        lv = [x for x in sets["live"] if x["side"] == side]
        out["sets"][side] = {"live": st(lv, mid), "4hx": st(allr, mid), "added": st(added, mid)}
        print(f"\n## {side}: live {st(lv, mid)}\n   4hx {st(allr, mid)}\n   추가분 {st(added, mid)}")
        for label, tr in (("all", allr), ("added", added)):
            base, found = scan(tr, side, mid)
            keep = [f for f in found if f[5]]
            keep.sort(key=lambda f: -(f[3]["합계"] - base["합계"]))
            out["rules"][f"{side}|{label}"] = [{"feat": f[0], "op": f[1], "thr": f[2], "kept": f[3], "dropped_n": f[4], "mono": f[5]} for f in keep]
            print(f"  [{label}] 기준 {base}")
            for f in keep[:12]:
                warn = " ⚠️버림<10" if f[4] < 10 else ""
                print(f"    keep {f[0]}{f[1]}{f[2]}: 남김 n{f[3]['n']} 합{f[3]['합계']:+.0f} 승{f[3]['승률']} 최악{f[3]['최악']:+.0f} 낙폭{f[3]['낙폭']:+.0f} "
                      f"앞{f[3]['앞']:+.0f} 뒤{f[3]['뒤']:+.0f} | 버림 n{f[4]}{warn}")
        # 기존 설정 키 그대로의 고정 문턱 표 (사장님 보고용)
        fixed = {"SHORT": [("drop", ">=", v) for v in (5, 8, 10, 12, 15, 20)] + [("btc72", ">=", v) for v in (-3, 0, 3)] + [("btc72", "<=", v) for v in (-3, 0, 3)],
                 "LONG": [("brk", "<=", v) for v in (3, 5, 8, 10, 15)] + [("dip", "<=", v) for v in (10, 15, 20, 25)] + [("btc72", ">=", v) for v in (-3, 0, 3)]}[side]
        out.setdefault("fixed", {})[side] = {}
        for label, tr in (("all", allr), ("added", added)):
            for k, op, v in fixed:
                sel = [x for x in tr if x["f"].get(k) is None or ((x["f"][k] >= v) if op == ">=" else (x["f"][k] <= v))]
                s2 = st(sel, mid)
                out["fixed"][side][f"{label}|{k}{op}{v}"] = {**s2, "dropped": len(tr) - len(sel)}
                print(f"  고정[{label}] {k}{op}{v}: n{s2['n']} 합{s2['합계']:+.0f} 승{s2['승률']} 최악{s2['최악']:+.0f} 낙폭{s2['낙폭']:+.0f} 앞{s2['앞']:+.0f} 뒤{s2['뒤']:+.0f} 버림{len(tr) - len(sel)}")
        # 청산 변형
        ex = {}
        variants = [("지금", {})]
        if side == "SHORT":
            for buf in (0.05, 0.08, 0.12):
                variants.append((f"SL 고점+{int(buf * 100)}%", {"slf": buf}))
        for ts in (24, 48, 96):
            variants.append((f"시간손절 {ts}h", {"time_stop_h": ts}))
        for frac, mv in ((0.5, 0.0625 if side == "SHORT" else 0.10),):
            variants.append((f"절반익절 {mv * 100:.1f}%+본전", {"partial": (frac, mv)}))
        for vname, kw in variants:
            trs = []
            for x in allr:
                kk = dict(kw)
                if "slf" in kk:
                    buf = kk.pop("slf")
                    kk["sl"] = min(x["peak"] * (1 + buf), x["e"] * (1 + p.short_max_sl))
                r = path_variant(data[x["sym"]], idx[x["sym"]], x, p.hold_ms, **kk)
                if r:
                    trs.append({**r, "T": x["T"]})
            ex[vname] = st(trs, mid)
            v = ex[vname]
            print(f"  청산 {vname:16s} n{v['n']} 합{v['합계']:+.0f} 승{v['승률']} 최악{v['최악']:+.0f} 낙폭{v['낙폭']:+.0f} 앞{v['앞']:+.0f} 뒤{v['뒤']:+.0f}")
        out["exits"][side] = ex
    json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "pump_relax_filter_study_2026_12_07.json"), "w", encoding="utf-8"),
              ensure_ascii=False, default=str)


if __name__ == "__main__":
    main()
