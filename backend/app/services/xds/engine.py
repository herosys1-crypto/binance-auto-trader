"""Fix 557 상태 머신 · 최고점 추적 · 진입 전략 A/B/C · 공통 진입 금지 필터 (기획서 2·8·9·11장).

순수 함수: run(X, t, cfg, ext) → (신호 목록, 이벤트 목록, 봉별 상태). 주문 없음.
봉 i 의 판단은 봉 0..i 의 확정값만 쓴다. 스윙 고·저점은 오른쪽 확인봉 2개가 지난 뒤(i-2)에만 쓴다.
같은 이벤트·같은 전략은 한 번만(COOLDOWN). 이벤트는 마지막 신고가 뒤 event_hours(실제 시각) 지나면 만료·초기화."""
from __future__ import annotations

import math

from . import scoring as S

STATES = ("NORMAL", "WATCH", "OVERHEATED", "PEAK_TRACKING", "EXHAUSTION", "SHORT_READY", "SHORT_ENTRY",
          "POSITION_MANAGEMENT", "COOLDOWN")


def _f(x) -> float:
    return float(x) if x is not None and not (isinstance(x, float) and math.isnan(x)) else float("nan")


def _gt(a, b) -> bool:
    return not (math.isnan(a) or math.isnan(b)) and a > b


def _new_event(X, i, eid, ov, t) -> dict:
    g = lambda k: _f(X[k][i])   # noqa: E731
    return dict(id=eid, start=i, start_t=int(t[i]), obv_start=_f(X["obv"][i - 1]) if i else g("obv"),
                start_px=_f(X["o"][i]), hi=g("h"), hi_i=i, hist_peak=max(g("hist"), 0.0) if not math.isnan(g("hist")) else 0.0,
                rsi6_peak=g("rsi6") if not math.isnan(g("rsi6")) else 0.0, gap_peak=g("rsi_gap") if not math.isnan(g("rsi_gap")) else 0.0,
                cci_peak=g("cci9") if not math.isnan(g("cci9")) else -1e9, obv_peak=g("obv"), vol_peak=g("v"),
                vr_peak=g("volume_ratio") if not math.isnan(g("volume_ratio")) else 0.0,
                mid_gap_peak=g("bb_mid_gap_pct") if not math.isnan(g("bb_mid_gap_pct")) else -1e9, peak_overheat=ov, entered=set(), swing_hi=None, swing_lo=None, end=None)


def _update(ev, X, i, ov) -> bool:
    new_high = X["h"][i] > ev["hi"]
    if new_high:
        ev["hi"], ev["hi_i"] = float(X["h"][i]), i
        ev["swing_hi"] = ev["swing_lo"] = None          # 새 고점 → 반전 후보 재평가
    for k, src in (("hist_peak", "hist"), ("rsi6_peak", "rsi6"), ("gap_peak", "rsi_gap"), ("cci_peak", "cci9"),
                   ("obv_peak", "obv"), ("vol_peak", "v"), ("vr_peak", "volume_ratio"), ("mid_gap_peak", "bb_mid_gap_pct")):
        x = _f(X[src][i])
        if not math.isnan(x) and x > ev[k]:
            ev[k] = x
    ev["peak_overheat"] = max(ev["peak_overheat"], ov)
    return bool(new_high)


def _swings(X, i, ev, right: int):
    """확인된 피벗(j = i-right) 를 이벤트 고점 뒤에서만 기록."""
    j = i - right
    if j - right < 0 or j <= ev["hi_i"]:
        return
    h, l = X["h"], X["l"]
    if all(h[j] > h[j - k] for k in range(1, right + 1)) and all(h[j] >= h[j + k] for k in range(1, right + 1)):
        ev["swing_hi"] = (j, float(h[j]))
    if all(l[j] < l[j - k] for k in range(1, right + 1)) and all(l[j] <= l[j + k] for k in range(1, right + 1)):
        ev["swing_lo"] = (j, float(l[j]))


def blocked(X, i, ev, cfg, ext, new_high: bool) -> list[str]:
    F = cfg["filters"]; R = cfg["risk"]; why = []
    h, c, o, v = X["hist"], X["c"], X["o"], X["v"]
    if F["histogram_expanding"] and _gt(h[i], 0) and _gt(h[i], h[i - 1]):
        why.append("히스토그램 확대")
    if F["new_high"] and (new_high or (_f(X["rsi6"][i]) >= ev["rsi6_peak"] and _f(X["obv"][i]) >= ev["obv_peak"] and i > ev["start"])):
        why.append("신고점 갱신")
    w0 = max(0, i - F["walk_window"] + 1)
    if F["band_walking"] and sum(_gt(c[k], X["bb_up"][k]) for k in range(w0, i + 1)) >= F["walk_bars"]:
        why.append("밴드 워킹")
    if F["renewed_volume_pump"] and c[i] > o[i] and _f(X["volume_ratio"][i]) >= F["repump_vol"] and (c[i] - o[i]) >= F["repump_body_atr"] * _f(X["atr14"][i]):
        why.append("거래량 재급증 장대양봉")
    fund = ext.get("funding_prev_day") if ext else None
    if fund is not None and not math.isnan(_f(fund[i])) and fund[i] <= F["neg_funding_daily"]:
        why.append("극단적 음수 펀딩")
    qw = [v[k] * c[k] for k in range(max(0, i - 19), i + 1)]; qw = [x for x in qw if x == x]    # numpy.nanmean 과 같음
    qv = math.fsum(qw) / len(qw) if qw else float("nan")
    if not qv >= F["min_quote_vol_4h"]:
        why.append("유동성 부족")
    if c[i] <= ev["hi"] * (1 - F["max_drop_from_peak"]):
        why.append("고점 대비 과도한 하락")
    btc = ext.get("btc_ret24") if ext else None
    if btc is not None and _f(btc[i]) >= F["btc_rise_24h"]:
        why.append("BTC 급상승")
    stop = ev["hi"] + _f(X["atr14"][i]) * R["stop_atr"]; e = float(c[i])
    tgt = _f(X["bb_mid"][i]) if F["rr_target"] == "bb_mid" else ev["start_px"]
    cost = e * (2 * R["taker_fee"] + 2 * R["slippage"])
    rr = (e - tgt - cost) / (stop - e + cost) if stop > e and not math.isnan(tgt) else float("nan")
    if not rr >= F["min_rr"]:
        why.append("손익비 부족")
    return why


def run(X: dict, t, cfg: dict, ext: dict | None = None, start: int = 60):
    """반환: signals[{i, strategy, event_id, …지표 스냅샷, blocked}] · events[…] · state[봉별 문자열]."""
    n = len(X["c"]); exp_ms = cfg["event_hours"] * 3_600_000
    ov_all, parts = S.overheat(X, cfg); St = cfg["state"]; SG = cfg["strategies"]
    state = ["NORMAL"] * n; signals, events = [], []; ev = None; eid = 0
    for i in range(min(start, n), n):
        ov = float(ov_all[i]); new_high = False
        if ev is not None and int(t[i]) - int(t[ev["hi_i"]]) > exp_ms:      # 실제 경과 시간(봉 누락에도 정확)
            ev["end"] = i; events.append(ev); ev = None
        if ev is None:
            if ov >= St["overheated"]:
                eid += 1; ev = _new_event(X, i, eid, ov, t); new_high = True; state[i] = "OVERHEATED"
            else:
                state[i] = "WATCH" if ov >= St["watch"] else "NORMAL"
                continue
        else:
            new_high = _update(ev, X, i, ov)
        _swings(X, i, ev, SG["C"]["swing_right"])
        ex, fl = S.exhaustion(X, i, ev, cfg)
        state[i] = ("PEAK_TRACKING" if new_high else "SHORT_READY" if ex >= 60 else "EXHAUSTION" if ex >= 30 else "PEAK_TRACKING")
        if ev["entered"] and state[i] != "PEAK_TRACKING":
            state[i] = "COOLDOWN"
        hist, c, o = X["hist"], X["c"], X["o"]
        hp = ev["hist_peak"]; hd = (hp - _f(hist[i])) / hp * 100 if hp > 0 and not math.isnan(_f(hist[i])) else float("nan")
        r6 = _f(X["rsi6"][i]); rdrop = ev["rsi6_peak"] - r6 if not math.isnan(r6) else float("nan")
        up = _f(X["bb_up"][i]); pk = ev["peak_overheat"]
        sig = {}
        a = SG["A"]
        sig["A"] = a["on"] and pk >= a["peak_overheat"] and ex >= a["exhaustion"] and hd >= a["hist_decline"] and rdrop >= a["rsi_drop"] \
            and _f(X["upper_wick"][i]) >= a["wick"] and c[i] < o[i] and c[i] < up
        b = SG["B"]
        sig["B"] = b["on"] and i >= 2 and pk >= b["peak_overheat"] and ex >= b["exhaustion"] and hd >= b["hist_decline"] \
            and _gt(_f(hist[i - 1]), _f(hist[i])) and _gt(_f(hist[i - 2]), _f(hist[i - 1])) and r6 < b["rsi6_below"] and c[i] < up and c[i] < X["l"][i - 1]
        cc = SG["C"]; sh, sl = ev["swing_hi"], ev["swing_lo"]
        sig["C"] = cc["on"] and pk >= cc["peak_overheat"] and ex >= cc["exhaustion"] and sh is not None and sh[1] < ev["hi"] \
            and sl is not None and c[i] < sl[1] and c[i] < X["ema7"][i] and _gt(0.0, _f(hist[i]))
        G = cfg["gates"]
        gate = ev["vr_peak"] >= G["vr_peak_min"] and ev["rsi6_peak"] >= G["rsi6_peak_min"] and ev["cci_peak"] >= G["cci_peak_min"] \
            and ev["mid_gap_peak"] >= G["mid_gap_peak_min"]
        hit = [k for k, on in sig.items() if on and gate and k not in ev["entered"]]
        if not hit:
            continue
        why = blocked(X, i, ev, cfg, ext, new_high)
        snap = dict(i=i, t=int(t[i]), event_id=ev["id"], close=float(c[i]), event_high=ev["hi"], event_hi_i=ev["hi_i"],
                    event_start_px=ev["start_px"], overheat=ov, peak_overheat=pk, exhaustion=ex, exh_flags=fl,
                    hist=_f(hist[i]), hist_peak=hp, hist_decline=hd, rsi6=r6, rsi6_peak=ev["rsi6_peak"],
                    cci=_f(X["cci9"][i]), cci_peak=ev["cci_peak"], obv=_f(X["obv"][i]), obv_peak=ev["obv_peak"],
                    obv_start=ev["obv_start"], vol_peak=ev["vol_peak"], vr_peak=ev["vr_peak"], mid_gap_peak=ev["mid_gap_peak"], atr=_f(X["atr14"][i]),
                    bb_up=up, bb_mid=_f(X["bb_mid"][i]), upper_wick=_f(X["upper_wick"][i]),
                    pump_24=_f(X["pump_24"][i]), parts={k: float(v[ev["hi_i"]]) for k, v in parts.items()}, blocked=why)
        for k in hit:
            signals.append({**snap, "strategy": k})
            if not why:
                ev["entered"].add(k); state[i] = "SHORT_ENTRY"
    if ev is not None:
        events.append(ev)
    return signals, events, state
