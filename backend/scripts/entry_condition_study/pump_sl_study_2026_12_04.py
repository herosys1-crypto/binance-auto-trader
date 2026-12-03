"""급등 정점 — 손절 사례 분석 (2026-12-04 사장님 「손절한 경우을 분석하고 그런 문제가 없거나 적게 전략을 만들어줘」).

자료·상태 전이 = pump_mtf_study_2026_12_03.py 와 같다(운영 판정 부품 그대로). 추가로
  ① 진입 순간의 특징(봉 길이 기준 — 미래 값 없음)을 남기고
  ② 진입 뒤 1시간봉 경로(최대 유리 MFE · 최대 불리 MAE)를 남긴다.
출력: 손절 vs 나머지 특징 비교 · 후보 필터/청산 변형의 앞·뒤 반기 성적 (json + 화면).
판정 무변경 · 연구 전용.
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
FAMS = [("4H", 4, {}), ("1h", 1, {"rise48": 1.5}), ("1d", 24, {})]


def btc_ret(btc, T, hours):
    """T 직전 hours 시간 BTC 수익률(%) — T 이전 봉만."""
    i = btc["idx"].get(T - H)
    j = btc["idx"].get(T - H - hours * H)
    if i is None or j is None:
        return None
    return (btc["c"][i] / btc["c"][j] - 1) * 100


def simulate(sym, rows, span, p, btc):
    b, sig = M.series(rows, span, 0, p)
    pts = [(x["t"] + span * H, i) for i, x in enumerate(b) if i >= 42]
    tf = span * H
    e3_ms, watch_ms = p.e3_window * tf, p.watch_bars * tf
    trades, st, hi = [], {"mode": "IDLE"}, 0
    for T, i in pts:
        while hi < len(rows) and rows[hi][0] + H <= T:
            t, bo, bh, bl, bc, _ = rows[hi]
            hi += 1
            if st["mode"] in ("SHORT", "LONG") and t >= st["entry_t"]:
                side, e = st["mode"], st["entry"]
                fav = (e / bl - 1) if side == "SHORT" else (bh / e - 1)
                adv = (bh / e - 1) if side == "SHORT" else (1 - bl / e)
                st["path"].append((t, round(fav * 100, 2), round(adv * 100, 2), bc))
                ex = why = None
                if side == "SHORT":
                    if bh >= st["sl"]: ex, why = max(bo, st["sl"]), "SL"
                    elif bl <= st["tp"]: ex, why = st["tp"], "TP"
                else:
                    if bl <= st["sl"]: ex, why = min(bo, st["sl"]), "SL"
                    elif bh >= st["tp"]: ex, why = st["tp"], "TP"
                if ex is None and t + H - st["entry_t"] >= p.hold_ms:
                    ex, why = bc, "EXP"
                if ex is not None:
                    trades.append({"sym": sym, "side": side, "t": st["entry_t"], "entry": e, "sl": st["sl"], "tp": st["tp"],
                                   "roi": PF.roi_pct(side, e, ex, p.leverage), "why": why, "out": t + H,
                                   "f": st["f"], "path": st["path"]})
                    st = {"mode": "IDLE", "last_sig_t": st["last_sig_t"]}
        x = b[i]
        if st["mode"] == "IDLE":
            last = st.get("last_sig_t")
            if sig[i] and (last is None or T - last >= p.cooldown_ms):
                hi7 = max(y["h"] for y in b[i - 42:i + 1])
                st = {"mode": "WATCH", "sig_T": T, "sig_i": i, "last_sig_t": T, "hi7": hi7, "peak": hi7,
                      "low": x["l"], "prior": PF.had_prior_pump(b, i, p),
                      "rise": b[i - 1]["c"] / b[i - 13]["c"]}
            else:
                continue
        if st["mode"] == "WATCH":
            if T != st["sig_T"]:
                st["peak"] = max(st["peak"], x["h"])
                st["low"] = min(st["low"], x["l"])
            side = None
            if T != st["sig_T"] and x["c"] > st["hi7"]:
                side = "LONG"
            elif not st["prior"] and T - st["sig_T"] <= e3_ms and PF.is_e3(b, i):
                side = "SHORT"
            if side:
                e = x["c"]
                lo20 = min(y["l"] for y in b[max(0, i - 120):i + 1])
                f = {
                    "bars": i - st["sig_i"],                                   # 신호 뒤 봉 수
                    "rise": round(st["rise"], 2),                              # 신호 48봉 상승 배수
                    "dd_pk": round((1 - e / st["peak"]) * 100, 1),             # 진입가가 감시 중 최고가 아래 몇 %
                    "dip": round((1 - st["low"] / st["hi7"]) * 100, 1),         # 감시 중 최저가가 hi7 아래 몇 %
                    "brk": round((e / st["hi7"] - 1) * 100, 1),                # 진입가가 hi7 위 몇 % (LONG)
                    "rsi": round(x["rsi6"] or 0, 0),
                    "bbw": round((x["up"] - x["dn"]) / x["mb"], 2) if x["mb"] else None,
                    "pos": round((e - x["dn"]) / (x["up"] - x["dn"]), 2) if x["up"] > x["dn"] else None,   # 볼밴 안 위치
                    "body": round((x["c"] / x["o"] - 1) * 100, 1),
                    "rng": round((x["h"] / x["l"] - 1) * 100, 1),
                    "from_lo": round(e / lo20, 2),                             # 20일 저점 대비 배수
                    "prior": st["prior"],
                    "btc24": btc_ret(btc, T, 24), "btc72": btc_ret(btc, T, 72),
                    "sl_pct": None,
                }
                if side == "LONG":
                    sl, tp = e * (1 - p.long_sl), e * (1 + p.long_tp)
                else:
                    sl, tp = min(st["peak"] * (1 + p.short_peak_buf), e * (1 + p.short_max_sl)), e * (1 - p.short_tp)
                f["sl_pct"] = round(abs(sl / e - 1) * 100, 1)
                st = {"mode": side, "entry": e, "entry_t": T, "sl": sl, "tp": tp, "last_sig_t": st["last_sig_t"], "f": f, "path": []}
                continue
            if T - st["sig_T"] >= watch_ms:
                st = {"mode": "IDLE", "last_sig_t": st["last_sig_t"]}
    return trades


def main():
    data = {}
    for f in sorted(glob.glob(os.path.join(M.D, "*.json"))):
        rows = json.load(open(f))
        if len(rows) >= 240:
            data[os.path.basename(f)[:-5]] = rows
    br = data["BTCUSDT"]
    btc = {"idx": {r[0]: k for k, r in enumerate(br)}, "c": [r[4] for r in br]}
    t0 = min(r[0][0] for r in data.values()); t1 = max(r[-1][0] for r in data.values()) + H
    out = {"t0": t0, "t1": t1, "fams": {}}
    for name, span, kw in FAMS:
        p = replace(PF.Params(), **kw)
        tr = []
        for s, rows in data.items():
            tr += simulate(s, rows, span, p, btc)
        out["fams"][name] = tr
        print(name, len(tr), flush=True)
    json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "pump_sl_trades_2026_12_04.json"), "w"), ensure_ascii=False)


if __name__ == "__main__":
    main()
