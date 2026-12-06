"""급등 정점 4시간봉 — 조건 완화 + 불리할 때 한 번 2~3배 추가 진입 연구 (2026-12-07 사장님
「모니터링 하는 심볼코인들중에서 조건이 완화해서 진입했을때 손실이 나는 경우를 파악해서 추가로 한번정도 초기 투자의 2-3배 진입을
한번 했는데 수익이 많이 나는 패턴이 있는지 확인해줘」). 연구 전용 · 판정 무변경.

자료: cache_1h_all/<SYM>.json (1시간봉 180일 · 전 종목). 4H 봉·지표·신호·e3·prior 판정은 운영 모듈(app.services.pump_flip) 그대로.
상태 전이 = pump_sl_study_2026_12_04.py 와 같다(IDLE → 신호 → WATCH → LONG/SHORT → 1시간봉으로 손절·익절·10일 기한).
무장(24h +30%) 은 적용하지 않음(앞 연구와 같음).

돈 가정 (Claude가 정함):
  1차 = 증거금 100 · 레버 2 → 명목 200. 추가 = 1차의 k배(2·3) 를 **1시간봉 종가**에서 한 번(그 봉 마감에 결정 가능 = 미래 참조 없음).
  비용 = 체결마다 명목 × 0.1%(수수료 0.05 + 슬리피지 0.05) · 펀딩 미반영.
  추가 뒤 손절가 = 1차 손절가 그대로(가격 위험 한도 고정) · 익절가 = 두 가지
     tp_avg  : 평균 단가 기준 같은 비율(LONG +25% · SHORT −12.5%)
     tp_orig : 1차 익절가 그대로
  추가 방아쇠(진입가 대비 불리한 1시간봉 종가):
     adv5 / adv8 / adv10 : 종가가 5·8·10% 불리
     rev8 : 진입 뒤 최대 불리 ≥ 8% 이고 그 1시간봉이 유리한 방향 봉(LONG 양봉 · SHORT 음봉) 으로 마감 = 되돌림 확인
  손절가보다 먼저 와야 추가(손절 너머면 추가 없음).
  격리 2배 강제청산 ≈ 평균가에서 ~49% 불리 → 경로 중 평균가 대비 최대 불리를 기록해 45% 넘으면 경고.
조건 완화 변형: base(운영 4H: rise48 2.0·폭 1.0·RSI 80·LONG dip≤30%) → R1 rise 1.5 → R2 +RSI 75 → R3 +폭 0.8 → R4 +prior 도 SHORT 허용.
출력: 화면 표 + pump_add_study_2026_12_07.json
"""
import glob
import json
import os
import sys
from dataclasses import replace

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
from app.services import pump_flip as PF  # noqa: E402

import pump_mtf_study_2026_12_03 as M  # noqa: E402

H = M.H
COST = 0.001            # 체결당 명목 비율
UNIT = 200.0            # 1차 명목 (증거금 100 × 레버 2)
RELAX = [
    ("base", {}, False),
    ("R1 rise1.5", {"rise48": 1.5}, False),
    ("R2 +rsi75", {"rise48": 1.5, "rsi": 75.0}, False),
    ("R3 +폭0.8", {"rise48": 1.5, "rsi": 75.0, "width": 0.8}, False),
    ("R4 +prior SHORT", {"rise48": 1.5, "rsi": 75.0, "width": 0.8}, True),
]
LONG_MAX_DIP = 0.30     # 운영 4H 설정
TRIG = ["none", "adv5", "adv8", "adv10", "rev8"]
MULTS = [2, 3]
TPM = ["tp_avg", "tp_orig"]


def entries(sym, b, sig, p, allow_prior):
    """신호·WATCH 전이 → 진입 목록 (4H 마감 시각 T, 방향, 진입가, 손절, 익절, 특징)."""
    tf = 4 * H
    e3_ms, watch_ms = p.e3_window * tf, p.watch_bars * tf
    out, st = [], {"mode": "IDLE"}
    for i in range(42, len(b)):
        x = b[i]
        T = x["t"] + tf
        if st["mode"] in ("LONG", "SHORT"):
            if T < st["busy_until"]:
                continue
            st = {"mode": "IDLE", "last_sig_t": st["last_sig_t"]}
        if st["mode"] == "IDLE":
            last = st.get("last_sig_t")
            if sig[i] and (last is None or T - last >= p.cooldown_ms):
                hi7 = max(y["h"] for y in b[i - 42:i + 1])
                st = {"mode": "WATCH", "sig_T": T, "sig_i": i, "last_sig_t": T, "hi7": hi7, "peak": hi7, "low": x["l"],
                      "prior": PF.had_prior_pump(b, i, p), "rise": b[i - 1]["c"] / b[i - 13]["c"]}
            else:
                continue
        if st["mode"] == "WATCH":
            if T != st["sig_T"]:
                st["peak"] = max(st["peak"], x["h"]); st["low"] = min(st["low"], x["l"])
            side = None
            if T != st["sig_T"] and x["c"] > st["hi7"]:
                dip = 1 - st["low"] / st["hi7"]
                if dip <= LONG_MAX_DIP:
                    side = "LONG"
                else:
                    st = {"mode": "IDLE", "last_sig_t": st["last_sig_t"]}
                    continue
            elif (allow_prior or not st["prior"]) and T - st["sig_T"] <= e3_ms and PF.is_e3(b, i):
                side = "SHORT"
            if side:
                e = x["c"]
                if side == "LONG":
                    sl, tp = e * (1 - p.long_sl), e * (1 + p.long_tp)
                else:
                    sl, tp = min(st["peak"] * (1 + p.short_peak_buf), e * (1 + p.short_max_sl)), e * (1 - p.short_tp)
                f = {"bars": i - st["sig_i"], "rise": round(st["rise"], 2), "rsi": round(x["rsi6"] or 0),
                     "bbw": round((x["up"] - x["dn"]) / x["mb"], 2) if x["mb"] else None, "prior": st["prior"],
                     "dd_pk": round((1 - e / st["peak"]) * 100, 1), "dip": round((1 - st["low"] / st["hi7"]) * 100, 1),
                     "sl_pct": round(abs(sl / e - 1) * 100, 1)}
                out.append({"sym": sym, "side": side, "T": T, "e": e, "sl": sl, "tp": tp, "f": f})
                st = {"mode": side, "last_sig_t": st["last_sig_t"], "busy_until": T + p.hold_ms}   # 아래 경로에서 정확히 끝나지만 겹침 방지는 보수적으로
                continue
            if T - st["sig_T"] >= watch_ms:
                st = {"mode": "IDLE", "last_sig_t": st["last_sig_t"]}
    return out


def run_path(rows, idx, en, trig, k, tpm, hold_ms):
    """한 진입의 1시간봉 경로를 따라 청산. 추가 방아쇠는 1시간봉 종가에서 판정·체결."""
    side, e, sl, tp0 = en["side"], en["e"], en["sl"], en["tp"]
    sgn = 1 if side == "LONG" else -1
    j = idx.get(en["T"])
    if j is None:
        return None
    units = [(e, 1.0)]
    tp = tp0
    added = None
    worst_adv = 0.0
    max_adv = 0.0
    for q in range(j, len(rows)):
        t, o, h, l, c, _ = rows[q]
        avg = sum(px * u for px, u in units) / sum(u for _, u in units)
        adv_px = l if side == "LONG" else h
        worst_adv = max(worst_adv, (avg - adv_px) / avg * sgn * 100)
        ex = why = None
        if side == "LONG":
            if l <= sl: ex, why = min(o, sl), "SL"
            elif h >= tp: ex, why = tp, "TP"
        else:
            if h >= sl: ex, why = max(o, sl), "SL"
            elif l <= tp: ex, why = tp, "TP"
        if ex is None and t + H - en["T"] >= hold_ms:
            ex, why = c, "EXP"
        if ex is not None:
            tot_u = sum(u for _, u in units)
            gross = sum(u * UNIT * (ex - px) / px * sgn for px, u in units)
            cost = sum(u * UNIT * COST for _, u in units) + tot_u * UNIT * COST
            return {"pnl": gross - cost, "why": why, "out": t + H, "added": added, "units": tot_u, "worst_adv": round(worst_adv, 1),
                    "add_mae_px": round(max_adv, 1)}
        # 봉 마감 뒤 추가 판정 (이 봉 종가)
        adv_c = (e - c) / e * sgn * 100
        max_adv = max(max_adv, (e - (l if side == "LONG" else h)) / e * sgn * 100)
        if added is None and trig != "none":
            fire = False
            if trig.startswith("adv"):
                fire = adv_c >= float(trig[3:])
            elif trig == "rev8":
                fire = max_adv >= 8 and ((c > o) if side == "LONG" else (c < o))
            beyond_sl = (c <= sl) if side == "LONG" else (c >= sl)
            if fire and not beyond_sl:
                units.append((c, float(k)))
                added = {"t": t + H, "px": c, "adv": round(adv_c, 1)}
                if tpm == "tp_avg":
                    avg = sum(px * u for px, u in units) / sum(u for _, u in units)
                    tp = avg * (1 + 0.25) if side == "LONG" else avg * (1 - 0.125)
    return None   # 자료 끝까지 열림 → 제외


def stats(tr, mid):
    tr = sorted(tr, key=lambda x: x["out"])
    n = len(tr)
    tot = sum(x["pnl"] for x in tr)
    cum = peak = dd = 0.0
    for x in tr:
        cum += x["pnl"]; peak = max(peak, cum); dd = min(dd, cum - peak)
    return {"n": n, "합계": round(tot, 1), "승률": round(100 * sum(x["pnl"] > 0 for x in tr) / n, 1) if n else None,
            "최악": round(min((x["pnl"] for x in tr), default=0), 1), "최대낙폭": round(dd, 1),
            "앞": round(sum(x["pnl"] for x in tr if x["T"] < mid), 1), "뒤": round(sum(x["pnl"] for x in tr if x["T"] >= mid), 1),
            "추가": sum(1 for x in tr if x["added"]), "손절": sum(x["why"] == "SL" for x in tr),
            "청산위험(평균대비≥45%)": sum(x["worst_adv"] >= 45 for x in tr), "최대증거금": round(max((x["units"] for x in tr), default=0) * 100)}


def main():
    data = {}
    for f in sorted(glob.glob(os.path.join(M.D, "*.json"))):
        rows = json.load(open(f))
        if len(rows) >= 240:
            data[os.path.basename(f)[:-5]] = rows
    t0 = min(r[0][0] for r in data.values()); t1 = max(r[-1][0] for r in data.values()) + H
    mid = (t0 + t1) / 2
    bars = {s: PF.indicators(M.agg(rows, 4, 0)) for s, rows in data.items()}
    idx = {s: {r[0]: k for k, r in enumerate(rows)} for s, rows in data.items()}
    out = {"t0": t0, "t1": t1, "symbols": len(data), "relax": {}}
    for name, kw, allow_prior in RELAX:
        p = replace(PF.Params(), **kw)
        ens = []
        for s, b in bars.items():
            sig = [PF.is_peak_signal(b, i, p) for i in range(len(b))]
            ens += entries(s, b, sig, p, allow_prior)
        res = {}
        for side in ("LONG", "SHORT", "ALL"):
            sub = [x for x in ens if side == "ALL" or x["side"] == side]
            for trig in TRIG:
                for k in (MULTS if trig != "none" else [0]):
                    for tpm in (TPM if trig != "none" else ["-"]):
                        tr = []
                        for en in sub:
                            r = run_path(data[en["sym"]], idx[en["sym"]], en, trig, k, tpm if tpm != "-" else "tp_avg", p.hold_ms)
                            if r:
                                tr.append({**r, "T": en["T"], "sym": en["sym"], "side": en["side"], "f": en["f"]})
                        key = f"{side}|{trig}|x{k}|{tpm}"
                        res[key] = stats(tr, mid)
                        if trig == "none":
                            res[key]["losers"] = [{"sym": x["sym"], "side": x["side"], "pnl": round(x["pnl"], 1), "why": x["why"], **x["f"]}
                                                  for x in tr if x["pnl"] < 0]
                            res[key]["winners_f"] = [x["f"] for x in tr if x["pnl"] >= 0]
        out["relax"][name] = res
        b0 = res["ALL|none|x0|-"]
        print(f"\n## {name}: 진입 {len(ens)} · 기본 합 {b0['합계']:+.0f} 승률 {b0['승률']} 낙폭 {b0['최대낙폭']:+.0f} ({b0['앞']:+.0f}/{b0['뒤']:+.0f})", flush=True)
        for key, v in res.items():
            if key.split("|")[1] == "none":
                print(f"  {key:28s} n{v['n']:4d} 합{v['합계']:+8.0f} 승{v['승률']} 최악{v['최악']:+.0f} 낙폭{v['최대낙폭']:+.0f} 앞{v['앞']:+.0f} 뒤{v['뒤']:+.0f} 손절{v['손절']}")
        for key, v in res.items():
            if key.split("|")[1] != "none":
                print(f"  {key:28s} n{v['n']:4d} 합{v['합계']:+8.0f} 승{v['승률']} 최악{v['최악']:+.0f} 낙폭{v['최대낙폭']:+.0f} 앞{v['앞']:+.0f} 뒤{v['뒤']:+.0f} 추가{v['추가']} 위험{v['청산위험(평균대비≥45%)']}")
    json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "pump_add_study_2026_12_07.json"), "w", encoding="utf-8"),
              ensure_ascii=False)


if __name__ == "__main__":
    main()
