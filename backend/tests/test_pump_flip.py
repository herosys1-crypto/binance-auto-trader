"""D-148 급등 정점 SHORT · 돌파 LONG — 판정 함수와 워커 한 종목 처리 시험."""
from app.services import pump_flip as PF
from app.workers import pump_flip_worker as W

H4 = 4 * 3_600_000
M15 = 15 * 60_000
T0 = 1_760_000_000_000 // H4 * H4


def _bar(i, o, h, l, c):
    return {"t": T0 + i * H4, "o": o, "h": h, "l": l, "c": c}


def pump_series(base_n=80, pump_n=14, step=1.09, prior=False):
    """평평한 바닥 → 4H 봉 pump_n 개 연속 상승 → 마지막에 음봉 하나 (정점 신호 봉)."""
    bars, px = [], 1.0
    for i in range(base_n):
        w = 0.002 * (1 if i % 2 else -1)
        if prior and 20 <= i < 34:                 # 신호 약 10일 전 앞선 급등(48h ×1.5 이상, 1.08^7≈1.71) 뒤 제자리
            px = px * 1.08 if i < 27 else px / 1.08
        bars.append(_bar(i, px, px * 1.003, px * 0.997, px * (1 + w)))
        px = bars[-1]["c"]
    for k in range(pump_n):
        o = px
        px = px * step
        bars.append(_bar(len(bars), o, px * 1.01, o * 0.995, px))
    o = px
    c = px * 0.95
    bars.append(_bar(len(bars), o, o * 1.005, c * 0.99, c))
    return bars


def test_signal_on_pump_red_bar_not_on_flat():
    b = PF.indicators(pump_series())
    assert PF.is_peak_signal(b, len(b) - 1, PF.Params())
    flat = PF.indicators([_bar(i, 1, 1.001, 0.999, 1) for i in range(100)])
    assert not any(PF.is_peak_signal(flat, i, PF.Params()) for i in range(len(flat)))


def _feed(bars, p=PF.Params(), st=None):
    st = st or PF.new_state()
    evs = []
    b = PF.indicators(bars)
    for i in range(len(b) - 1, len(b)):
        st, ev = PF.on_4h_close(st, b[:i + 1], p)
        evs += ev
    return st, evs


def _extend(bars, closes):
    out = list(bars)
    for c in closes:
        prev = out[-1]["c"]
        out.append(_bar(len(out), prev, max(prev, c) * 1.002, min(prev, c) * 0.998, c))
    return out


def test_short_after_e3_and_none_with_prior_pump():
    for prior, want_short in ((False, True), (True, False)):
        bars = pump_series(prior=prior)
        st, ev = _feed(bars)
        assert st["mode"] in ("WATCH", "SHORT")
        opened = [e for e in ev if e["type"] == "open"]
        k = 0
        while st["mode"] == "WATCH" and k < 12:   # 천천히 내려가며 히스토그램이 줄어든다
            bars = _extend(bars, [bars[-1]["c"] * 0.97])
            st, ev = _feed(bars, st=st)
            opened += [e for e in ev if e["type"] == "open"]
            k += 1
        assert bool([e for e in opened if e["side"] == "SHORT"]) is want_short
        if want_short:
            s = [e for e in opened if e["side"] == "SHORT"][0]
            assert s["sl"] <= s["price"] * 1.25 + 1e-12 and abs(s["tp"] - s["price"] * 0.875) < 1e-12


def test_breakout_goes_long_and_blocks_short():
    bars = pump_series()
    st, _ = _feed(bars)
    hi7 = st["hi7"]
    bars = _extend(bars, [hi7 * 1.03])               # 다음 봉 종가가 7일 최고가 위 → LONG
    st, ev = _feed(bars, st=st)
    assert st["mode"] == "LONG" and ev[-1]["side"] == "LONG"
    assert abs(st["sl"] - ev[-1]["price"] * 0.85) < 1e-12
    bars = _extend(bars, [bars[-1]["c"] * 0.96, bars[-1]["c"] * 0.95])
    for _ in range(2):
        st, ev = _feed(bars, st=st)
        assert not [e for e in ev if e["type"] == "open"]   # 포지션 중 새 진입 없음


def test_cooldown_ignores_second_signal_within_10_days():
    bars = pump_series()
    st, _ = _feed(bars)
    st = PF.new_state(st)                            # 사이클이 끝난 IDLE (last_sig_t 남음)
    again = pump_series()                           # 같은 모양 신호가 다시 와도 10일 안이면 무시
    st2, ev = _feed(again, st=st)
    assert st2["mode"] == "IDLE" and not ev
    st_old = {"mode": "IDLE", "last_sig_t": st["last_sig_t"] - 11 * 86_400_000}
    st3, ev3 = _feed(again, st=st_old)
    assert st3["mode"] == "WATCH"


def test_15m_exits_and_both_hit_is_stop():
    p = PF.Params()
    st = {"mode": "SHORT", "entry": 100.0, "entry_t": T0, "sl": 120.0, "tp": 87.5, "sig_t": T0 - H4}
    s, ev = PF.on_15m_bar(st, {"t": T0, "o": 100, "h": 121, "l": 80, "c": 100}, p)
    assert ev[0]["why"] == "손절" and abs(ev[0]["roi"] - (-40.2)) < 1e-9 and s["mode"] == "IDLE"
    s, ev = PF.on_15m_bar(st, {"t": T0, "o": 100, "h": 101, "l": 87, "c": 90}, p)
    assert ev[0]["why"] == "익절" and abs(ev[0]["roi"] - 24.8) < 1e-9
    s, ev = PF.on_15m_bar(st, {"t": T0 - M15, "o": 100, "h": 200, "l": 1, "c": 100}, p)
    assert not ev                                   # 진입 전 봉은 보지 않는다
    s, ev = PF.on_15m_bar(st, {"t": T0 + p.hold_ms - M15, "o": 100, "h": 101, "l": 99, "c": 101}, p)
    assert ev[0]["why"] == "기한"
    lg = {"mode": "LONG", "entry": 100.0, "entry_t": T0, "sl": 85.0, "tp": 125.0}
    s, ev = PF.on_15m_bar(lg, {"t": T0, "o": 100, "h": 130, "l": 84, "c": 100}, p)
    assert ev[0]["why"] == "손절" and abs(ev[0]["roi"] - (-30.2)) < 1e-9


def test_params_bad_values_keep_defaults():
    d = PF.Params()
    p = PF.Params.from_dict({"rise48": "nan", "width": -1, "rsi": "abc", "long_tp": 0, "nope": 3, "short_tp": "0.1",
                             "long_sl": 2, "leverage": 10, "e3_window": 1000})
    assert (p.rise48, p.width, p.rsi, p.long_tp, p.long_sl, p.leverage, p.e3_window) ==         (d.rise48, d.width, d.rsi, d.long_tp, d.long_sl, d.leverage, d.e3_window)
    assert p.short_tp == 0.1
    assert PF.Params.from_dict({"rsi": 101}).rsi == d.rsi
    assert PF.Params.from_dict(None) == d


def test_short_inputs_no_exception():
    assert PF.on_4h_close(PF.new_state(), [], PF.Params()) == (PF.new_state(), [])
    b = PF.indicators([_bar(i, 1, 1, 1, 1) for i in range(10)])
    assert PF.on_4h_close(PF.new_state(), b, PF.Params())[1] == []


# ─────────── 워커 한 종목 처리 (네트워크 없이) ───────────
def _rows(bars):
    """거래소 응답 모양 — 끝에 진행 중 봉 — 있어야 마지막 마감 봉이 확정(Fix 582)."""
    last = bars[-1]
    return [[b["t"], b["o"], b["h"], b["l"], b["c"], 0, b["t"] + H4 - 1, 0]
            for b in bars + [{"t": last["t"] + H4, **{k: last["c"] for k in "ohlc"}}]]


def test_worker_process_symbol_first_seen_and_stale():
    bars = pump_series()
    now = bars[-1]["t"] + H4 + 60_000                # 마지막 봉 마감 1분 뒤
    fetch = lambda s, iv, n, st=None: _rows(bars) if iv == "4h" else []
    st, ev = W.process_symbol("XUSDT", {}, fetch, now, PF.Params())
    assert st["mode"] == "WATCH" and st["last4"] == bars[-1]["t"] and any(e["type"] == "signal" for e in ev)
    st2, ev2 = W.process_symbol("XUSDT", dict(st), fetch, now, PF.Params())   # 같은 봉 다시 → 아무 일 없음
    assert st2 == st and ev2 == []
    stale = lambda s, iv, n, st=None: _rows(bars[:-1]) if iv == "4h" else []
    st3, ev3 = W.process_symbol("XUSDT", {}, stale, now, PF.Params())          # 묵은 응답 → 판정 안 함
    assert st3.get("mode", "IDLE") == "IDLE" and st3["last4"] == 0 and ev3 == []


def test_armed_from_tickers():
    t = [{"symbol": "AUSDT", "priceChangePercent": "35", "highPrice": "2", "lowPrice": "1.9"},
         {"symbol": "BUSDT", "priceChangePercent": "5", "highPrice": "3", "lowPrice": "1.9"},
         {"symbol": "CUSDT", "priceChangePercent": "5", "highPrice": "2", "lowPrice": "1.9"},
         {"symbol": "DBTC", "priceChangePercent": "90"}, {"symbol": "EUSDT", "priceChangePercent": "x"}]
    assert W._armed_from_tickers(t) == ["AUSDT", "BUSDT"]


def test_gap_through_stop_fills_at_open():
    p = PF.Params()
    st = {"mode": "SHORT", "entry": 100.0, "entry_t": T0, "sl": 120.0, "tp": 87.5}
    _, ev = PF.on_15m_bar(st, {"t": T0, "o": 140, "h": 150, "l": 139, "c": 145}, p)
    assert ev[0]["price"] == 140 and abs(ev[0]["roi"] - (-80.2)) < 1e-9      # 시가 갭 체결
    lg = {"mode": "LONG", "entry": 100.0, "entry_t": T0, "sl": 85.0, "tp": 125.0}
    _, ev = PF.on_15m_bar(lg, {"t": T0, "o": 70, "h": 72, "l": 60, "c": 65}, p)
    assert ev[0]["price"] == 70


def test_open_event_carries_signal_meta():
    bars = pump_series()
    st, _ = _feed(bars)
    bars = _extend(bars, [st["hi7"] * 1.03])
    st, ev = _feed(bars, st=st)
    o = [e for e in ev if e["type"] == "open"][0]
    assert o["sig_t"] == st["sig_t"] and o["hi7"] > 0 and o["prior"] is False


def _rows15(bars15):
    return [[b["t"], b["o"], b["h"], b["l"], b["c"], 0, b["t"] + M15 - 1, 0] for b in bars15]


def test_worker_replays_downtime_in_time_order():
    """정지 뒤 밀린 4H 봉에서 LONG 이 열리고, 그 뒤 15분봉에서 익절까지 한 회차에 순서대로."""
    bars = pump_series()
    st, _ = W.process_symbol("XUSDT", {}, lambda s, iv, n, st=None: _rows(bars) if iv == "4h" else [],
                             bars[-1]["t"] + H4 + 60_000, PF.Params())
    hi7 = st["hi7"]
    bars2 = _extend(bars, [hi7 * 1.03, hi7 * 1.05, hi7 * 1.06])          # 3봉 밀림: 첫 봉에서 LONG
    entry = bars2[len(bars)]["c"]
    t_entry = bars2[len(bars)]["t"] + H4
    b15 = []
    for k in range(32):                                                  # 진입 뒤 8시간: 중간에 +25% 닿음
        t = t_entry + k * M15
        px = entry * (1.3 if k == 10 else 1.01)
        b15.append({"t": t, "o": entry, "h": px, "l": entry * 0.99, "c": entry})
    now = bars2[-1]["t"] + H4 + 60_000
    fetch = lambda s, iv, n, start=None: _rows(bars2) if iv == "4h" else _rows15([b for b in b15 if start is None or b["t"] >= start])
    st2, ev = W.process_symbol("XUSDT", st, fetch, now, PF.Params())
    kinds = [(e["type"], e.get("side"), e.get("why")) for e in ev]
    assert kinds[0] == ("open", "LONG", None) and ("close", "LONG", "익절") in kinds
    assert st2["mode"] == "IDLE" and st2["last4"] == bars2[-1]["t"]


def test_worker_15m_missing_bars_do_not_freeze():
    """거래소에 없는 15분봉(빈 곳)이 있어도 있는 봉으로 청산 판정을 이어 간다 (커서가 멈추면 최대 15일 방치)."""
    st = {"mode": "SHORT", "entry": 100.0, "entry_t": T0, "sl": 120.0, "tp": 87.5, "last4": T0 - H4, "last15": T0}
    now = T0 + H4 - 60_000                                           # 새 4H 마감 없음
    gap = [{"t": T0 + 3 * M15, "o": 100, "h": 130, "l": 99, "c": 100},  # T0+M15·T0+2M15 없음
           {"t": now // M15 * M15, "o": 100, "h": 100, "l": 100, "c": 100}]  # 진행 중 봉 — 있어야 다 온 응답(Fix 579)
    fetch = lambda s, iv, n, start=None: _rows15(gap) if iv == "15m" else []
    st2, ev = W.process_symbol("XUSDT", st, fetch, now, PF.Params())
    assert ev and ev[0]["why"] == "손절" and st2["last15"] == T0 + 3 * M15 and st2["mode"] == "IDLE"
