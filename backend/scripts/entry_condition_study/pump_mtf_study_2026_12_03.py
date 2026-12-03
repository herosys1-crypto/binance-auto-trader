"""급등 정점 — 여러 봉 감시 연구 (2026-12-03 사장님 「4시간봉과 1일봉 그리고 1시간봉등등 2봉도 모든 봉을 참고해서
감시 수를 확보하고 실시간 모니터링에 진입하면 다른 결과도 가능한건 아닐까?」).

자료: cache_1h_all/<SYM>.json (fetch_1h_all_2026_12_03.py · 전 종목 1시간봉 180일).
판정 부품은 운영 모듈 그대로(app.services.pump_flip: indicators · is_peak_signal · had_prior_pump · is_e3 · roi_pct).
상태 전이는 on_4h_close 와 같은 순서를 시간 기준으로 다시 쓴 것(봉 길이가 바뀌어도 같은 뜻):
  IDLE → 정점 신호(재신호 10일 막기) → WATCH(신호 점 포함 e3_window 봉 안 MACD 2봉 감소면 SHORT · 그 전에 종가 > hi7 면 LONG ·
  watch_bars 봉 지나면 만료) → 포지션(손절·익절·기한 10일, 1시간봉 판정 · 한 봉에 둘 다면 손절 · 갭은 시가).
변형:
  base4    : 4H(UTC 0시 기준) — 지금 운영과 같음 (청산만 15분 → 1시간봉으로 거칠게)
  roll4    : 4H 봉을 1·2·3시간 밀린 것까지 4벌 → 매시간 판정 (= 「실시간 감시」, 판정 기준은 그대로)
  tf1h/2h/1d × 상승 배수 : 같은 봉 수 규칙을 다른 봉 길이에 (모양이 같은 더 작은/큰 급등)
주의: 무장(24h +30%) 은 적용하지 않음(신호 자체의 빈도·성적을 본다) · 펀딩 미반영 · 수수료 반영 · 증거금 100 기준(ROI% = USDT).
"""
import glob
import json
import os
import sys
from collections import defaultdict
from dataclasses import replace

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
from app.services import pump_flip as PF  # noqa: E402

H = 3_600_000
D = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache_1h_all")


def agg(rows, span_h, offset_h=0):
    """1시간봉 → span_h 시간봉 (시작 = (t/H - offset) 가 span 의 배수). 빠진 시간이 있으면 있는 봉으로."""
    out, cur = [], None
    for t, o, h, l, c, v in rows:
        k = ((t // H - offset_h) // span_h) * span_h + offset_h
        if cur is None or cur["k"] != k:
            if cur:
                out.append(cur)
            cur = {"k": k, "t": k * H, "o": o, "h": h, "l": l, "c": c, "n": 1}
        else:
            cur["h"] = max(cur["h"], h); cur["l"] = min(cur["l"], l); cur["c"] = c; cur["n"] += 1
    if cur:
        out.append(cur)
    return [b for b in out if b["n"] == span_h]          # 덜 찬 봉(상장 첫날·끝) 제외


def series(rows, span_h, offset_h, p):
    b = PF.indicators(agg(rows, span_h, offset_h))
    sig = [PF.is_peak_signal(b, i, p) for i in range(len(b))]
    return b, sig


def simulate(sym, rows, variant, p):
    span = variant["span"]
    offs = variant["offsets"]
    pts = []                                             # (마감 시각, 시리즈, 인덱스)
    ser = {}
    for o in offs:
        b, sig = series(rows, span, o, p)
        ser[o] = (b, sig)
        pts += [(x["t"] + span * H, o, i) for i, x in enumerate(b) if i >= 42]
    pts.sort()
    tf_ms = span * H
    e3_ms, watch_ms = p.e3_window * tf_ms, p.watch_bars * tf_ms
    trades, st = [], {"mode": "IDLE"}
    hrows = rows
    hi = 0
    for T, o, i in pts:
        # 이 판정 시각까지의 1시간봉으로 청산 먼저
        while hi < len(hrows) and hrows[hi][0] + H <= T:
            t, bo, bh, bl, bc, _ = hrows[hi]
            hi += 1
            if st["mode"] in ("SHORT", "LONG") and t >= st["entry_t"]:
                side, end = st["mode"], t + H
                ex = why = None
                if side == "SHORT":
                    if bh >= st["sl"]: ex, why = max(bo, st["sl"]), "손절"
                    elif bl <= st["tp"]: ex, why = st["tp"], "익절"
                else:
                    if bl <= st["sl"]: ex, why = min(bo, st["sl"]), "손절"
                    elif bh >= st["tp"]: ex, why = st["tp"], "익절"
                if ex is None and end - st["entry_t"] >= p.hold_ms:
                    ex, why = bc, "기한"
                if ex is not None:
                    trades.append({"sym": sym, "side": side, "t": st["entry_t"], "roi": PF.roi_pct(side, st["entry"], ex, p.leverage),
                                   "why": why, "out": end})
                    st = {"mode": "IDLE", "last_sig_t": st["last_sig_t"]}
        b, sig = ser[o]
        x = b[i]
        if st["mode"] == "IDLE":
            last = st.get("last_sig_t")
            if sig[i] and (last is None or T - last >= p.cooldown_ms):
                hi7 = max(y["h"] for y in b[i - 42:i + 1])
                st = {"mode": "WATCH", "sig_T": T, "last_sig_t": T, "hi7": hi7, "peak": hi7, "prior": PF.had_prior_pump(b, i, p)}
            else:
                continue
        if st["mode"] == "WATCH":
            if T != st["sig_T"]:
                st["peak"] = max(st["peak"], x["h"])
                if x["c"] > st["hi7"]:
                    e = x["c"]
                    st = {"mode": "LONG", "entry": e, "entry_t": T, "sl": e * (1 - p.long_sl), "tp": e * (1 + p.long_tp),
                          "last_sig_t": st["last_sig_t"]}
                    continue
            if not st["prior"] and T - st["sig_T"] <= e3_ms and PF.is_e3(b, i):
                e = x["c"]
                st = {"mode": "SHORT", "entry": e, "entry_t": T, "sl": min(st["peak"] * (1 + p.short_peak_buf), e * (1 + p.short_max_sl)),
                      "tp": e * (1 - p.short_tp), "last_sig_t": st["last_sig_t"]}
                continue
            if T - st["sig_T"] >= watch_ms:
                st = {"mode": "IDLE", "last_sig_t": st["last_sig_t"]}
    return trades


def summarize(name, trades, t0, t1, base_keys=None):
    days = (t1 - t0) / 86_400_000
    mid = (t0 + t1) / 2
    out = {"변형": name}
    for side in ("SHORT", "LONG", "합계"):
        tr = [x for x in trades if side == "합계" or x["side"] == side]
        n = len(tr)
        s = sum(x["roi"] for x in tr)
        out[side] = {"n": n, "승": sum(x["roi"] > 0 for x in tr), "합계": round(s, 1), "건당": round(s / n, 2) if n else None,
                     "앞": round(sum(x["roi"] for x in tr if x["t"] < mid), 1), "뒤": round(sum(x["roi"] for x in tr if x["t"] >= mid), 1),
                     "최악": round(min((x["roi"] for x in tr), default=0), 1)}
    out["하루"] = round(len(trades) / days, 2)
    # 동시 보유 최대
    ev = sorted([(x["t"], 1) for x in trades] + [(x["out"], -1) for x in trades])
    c = m = 0
    for _, d in ev:
        c += d; m = max(m, c)
    out["동시최대"] = m
    if base_keys is not None:
        new = [x for x in trades if not any(x["sym"] == s and x["side"] == sd and abs(x["t"] - t) <= 2 * 86_400_000 for s, sd, t in base_keys)]
        out["새로"] = {"n": len(new), "합계": round(sum(x["roi"] for x in new), 1)}
    return out


VARIANTS = [
    ("base4 (지금)", {"span": 4, "offsets": [0]}, {}),
    ("roll4 (4H 매시간)", {"span": 4, "offsets": [0, 1, 2, 3]}, {}),
    ("tf2h ×2.0", {"span": 2, "offsets": [0]}, {}),
    ("tf2h ×1.5", {"span": 2, "offsets": [0]}, {"rise48": 1.5}),
    ("tf1h ×2.0", {"span": 1, "offsets": [0]}, {}),
    ("tf1h ×1.5", {"span": 1, "offsets": [0]}, {"rise48": 1.5}),
    ("tf1h ×1.3", {"span": 1, "offsets": [0]}, {"rise48": 1.3}),
    ("tf1d ×2.0", {"span": 24, "offsets": [0]}, {}),
    ("tf1d ×1.5", {"span": 24, "offsets": [0]}, {"rise48": 1.5}),
    ("base4 ×1.5", {"span": 4, "offsets": [0]}, {"rise48": 1.5}),
    ("roll4 ×1.5", {"span": 4, "offsets": [0, 1, 2, 3]}, {"rise48": 1.5}),
]


def main():
    files = sorted(glob.glob(os.path.join(D, "*.json")))
    data = {}
    for f in files:
        rows = json.load(open(f))
        if len(rows) >= 24 * 10:
            data[os.path.basename(f)[:-5]] = rows
    t0 = min(r[0][0] for r in data.values()); t1 = max(r[-1][0] for r in data.values()) + H
    print(f"종목 {len(data)} · {(t1 - t0) / 86_400_000:.0f}일", flush=True)
    res, all_tr = [], {}
    base_keys = None
    only = set(sys.argv[1:])
    for name, v, kw in VARIANTS:
        if only and not any(name.startswith(o) for o in only):
            continue
        p = replace(PF.Params(), **kw)
        tr = []
        for s, rows in data.items():
            tr += simulate(s, rows, v, p)
        all_tr[name] = tr
        if base_keys is None:
            base_keys = [(x["sym"], x["side"], x["t"]) for x in tr]
            r = summarize(name, tr, t0, t1)
        else:
            r = summarize(name, tr, t0, t1, base_keys)
        res.append(r)
        print(json.dumps(r, ensure_ascii=False), flush=True)
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pump_mtf_result_2026_12_03.json")
    json.dump({"results": res, "trades": all_tr}, open(out, "w"), ensure_ascii=False)


if __name__ == "__main__":
    main()
