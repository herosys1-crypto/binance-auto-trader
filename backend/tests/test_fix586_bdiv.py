"""Fix 586 4시간봉 약세 다이버전스 감시 — 판정(services/bdiv.py) · 워커(bdiv_watch_worker) · API."""
import json

import pytest

from app.services import bdiv as D

H4 = D.H4


def series(last_high=1.001, last_close=0.97, last_low=0.92, last_vol=200.0, pull=0.975, rebound=1.025):
    """횡보 130봉 → 6봉 상승(전고점·큰 거래량) → 4봉 되밀림 → 3봉 반등 → 마지막 봉: 전고점을 살짝 넘고 아래로 마감."""
    b, px, t = [], 1.0, 0
    for _ in range(130):
        b.append(dict(t=t, o=px, h=px * 1.01, l=px * 0.99, c=px, v=100.0)); t += H4
    for _ in range(6):
        o = px; px *= 1.06; b.append(dict(t=t, o=o, h=px * 1.01, l=o * 0.995, c=px, v=400.0)); t += H4
    peak = b[-1]["h"]
    for _ in range(4):
        o = px; px *= pull; b.append(dict(t=t, o=o, h=o * 1.002, l=px * 0.995, c=px, v=150.0)); t += H4
    for _ in range(3):
        o = px; px *= rebound; b.append(dict(t=t, o=o, h=px * 1.003, l=o * 0.997, c=px, v=150.0)); t += H4
    b.append(dict(t=t, o=px, h=peak * last_high, l=px * last_low, c=px * last_close, v=last_vol))
    return b, peak


def test_all_seven_met_gives_signal():
    b, peak = series()
    s = D.signal(b)
    assert s is not None and s["peak"] == peak and s["high"] > peak and s["sig_t"] == b[-1]["t"]
    assert s["rsi"] < s["rsi_peak"] and s["cci"] < s["cci_peak"] and s["vol_ratio"] < 1


@pytest.mark.parametrize("why, kw", [
    ("전고점을 못 넘음", dict(last_high=0.999)),
    ("거래량이 전고점보다 많음", dict(last_vol=500.0)),
    ("되밀림 없음(3% 아래 종가 없음)", dict(pull=0.995, rebound=1.0)),
    ("마지막 봉이 올라 마감(RSI·OBV 상승)", dict(last_close=1.02, last_low=0.99)),
])
def test_breaking_one_condition_gives_none(why, kw):
    b, _ = series(**kw)
    assert D.signal(b) is None, why


def test_each_check_is_needed(monkeypatch):
    """신호가 나는 자료에서 지표 하나씩을 「조건 실패」로 바꾸면 신호가 없어진다(조건이 실제로 판정에 쓰인다)."""
    b, _ = series()
    base = {"rsi": D.rsi, "macd_hist": D.macd_hist, "obv": D.obv, "cci": D.cci}
    flips = {
        "rsi": lambda c, n=D.RSI_N: base["rsi"](c, n)[:-1] + [99.0],
        "macd_hist": lambda c: base["macd_hist"](c)[:-1] + [-1.0],
        "obv": lambda x: base["obv"](x)[:-1] + [1e18],
        "cci": lambda x, n=D.CCI_N: base["cci"](x, n)[:-1] + [1e9],
    }
    for name, f in flips.items():
        with monkeypatch.context() as m:
            m.setattr(D, name, f)
            assert D.signal(b) is None, name


def test_second_clause_vs_previous_bar_is_needed(monkeypatch):
    """「직전 봉보다 내려감」 뒷절만 깨도(전고점보다는 여전히 낮음) 신호가 없다 — RSI·MACD 막대·CCI 각각."""
    b, _ = series()
    real = {"rsi": D.rsi, "macd_hist": D.macd_hist, "cci": D.cci}
    win = b[-D.need_bars():]
    s0 = D.signal(b)
    pi = [i for i, x in enumerate(win) if x["t"] == s0["peak_t"]][0]

    def bump(name, ref_at_peak):
        def f(*a, **k):
            v = real[name](*a, **k)
            nv = v[-2] + abs(v[-2]) * 1e-6 + 1e-9                    # 직전 봉보다 아주 조금 높게
            if ref_at_peak:
                assert nv < v[pi], name                                 # 앞절(전고점보다 낮음)은 그대로 참
            return v[:-1] + [nv]
        return f
    for name, ref in (("rsi", True), ("macd_hist", False), ("cci", True)):
        with monkeypatch.context() as m:
            m.setattr(D, name, bump(name, ref))
            assert D.signal(b) is None, name


def test_obv_flat_is_not_down(monkeypatch):
    """OBV 가 그대로면(같은 종가) 「조금이라도 하락」이 아니다 — 같음은 신호 아님."""
    b, _ = series()
    real = D.obv
    monkeypatch.setattr(D, "obv", lambda x: (lambda o: o[:-1] + [o[-2]])(real(x)))
    assert D.signal(b) is None


def test_peak_tie_takes_later_bar():
    """전고점 고가가 같은 봉이 둘이면 나중 봉을 전고점으로 본다."""
    b, peak = series()
    pi = max(i for i, x in enumerate(b) if x["h"] == peak)
    b[pi - 2]["h"] = peak
    s = D.signal(b)
    assert s is not None and s["peak_t"] == b[pi]["t"]


def test_short_or_bad_input_is_none():
    b, _ = series()
    assert D.signal(b[-(D.need_bars() - 1):]) is None
    assert D.signal([]) is None


def test_trigger15_is_bb_upper_times_115():
    bars = [dict(t=i * D.M15, o=1, h=1, l=1, c=1.0 + (i % 2) * 0.1, v=1) for i in range(25)]
    w = [x["c"] for x in bars[-20:]]
    m = sum(w) / 20
    sd = (sum((x - m) ** 2 for x in w) / 20) ** 0.5
    g = D.trigger15(bars)
    assert g["upper"] == pytest.approx(m + 2 * sd) and g["trigger"] == pytest.approx((m + 2 * sd) * 1.15)
    assert D.trigger15(bars[:19]) is None


# ── 워커 ─────────────────────────────────────────────────────────────
class FakeRedis:
    def __init__(self): self.d, self.ttl = {}, {}
    def setex(self, k, s, v): self.d[k], self.ttl[k] = v, s
    def get(self, k): return self.d.get(k)
    def scan_iter(self, pat):
        p = pat.rstrip("*")
        return [k for k in list(self.d) if k.startswith(p)]


def _rows(bars, live=None):
    out = [[x["t"], x["o"], x["h"], x["l"], x["c"], x["v"], 0, 0] for x in bars]
    if live:
        out.append([live["t"], live["o"], live["h"], live["l"], live["c"], live["v"], 0, 0])
    return out


@pytest.fixture
def world(monkeypatch):
    from app.workers import bdiv_watch_worker as WK
    from app.services import scan_bars as SB
    b, peak = series()
    close = b[-1]["t"] + H4
    now = close + 14 * 60_000
    calls = []

    def fetch(sym, iv, limit, start):
        calls.append((sym, iv, limit))
        if iv == "4h":
            src = b if sym == "AUSDT" else series(last_high=0.99)[0]
            live = dict(t=close, o=1, h=1, l=1, c=1, v=1)
            return _rows(src[-(limit - 1):], live)
        k = [dict(t=close - (21 - i) * D.M15, o=1, h=1.0, l=1, c=1.0 + (i % 2) * 0.01, v=1) for i in range(21)]
        live = dict(t=now // D.M15 * D.M15, o=1, h=1.5, l=1, c=1.0, v=1)
        return _rows(k, live)

    class BC:
        def get_24hr_ticker(self): return [{"symbol": "AUSDT"}, {"symbol": "BUSDT"}, {"symbol": "XAUUSDT"}]
    monkeypatch.setattr("app.services.pump_flip_live.non_coin_symbols", lambda db, syms: {"XAUUSDT"})
    monkeypatch.setattr(SB.Source, "from_db", classmethod(lambda cls, db, fetch, now, worker: cls("rest", fetch, now, worker)))
    monkeypatch.setattr(WK.time, "sleep", lambda s: None)
    return WK, BC(), fetch, now, FakeRedis(), calls, b


def test_scan_records_only_signal_coins_and_board_shows_gap(world):
    WK, bc, fetch, now, r, calls, b = world
    stat = {"universe": 0, "sig": 0, "syms": [], "board": 0, "failed": 0, "skipped": None}
    WK.scan(None, bc, fetch, now, r, D.Params(), 24, stat)
    assert stat["universe"] == 2 and stat["syms"] == ["AUSDT"] and "bdiv:sig:BUSDT" not in r.d
    s = json.loads(r.d["bdiv:sig:AUSDT"])
    assert s["sig_t"] == b[-1]["t"] and s["until"] == b[-1]["t"] + H4 + 24 * 3_600_000
    rows = WK.board(r, fetch, now, D.Params(), stat)
    assert [x["symbol"] for x in rows] == ["AUSDT"]
    x = rows[0]
    assert x["trigger"] == pytest.approx(x["upper"] * 1.15) and x["touched"] is True      # 진행 중 15분봉 고가 1.5 ≥ 진입 자리
    assert x["gap_pct"] == pytest.approx(round((x["trigger"] / 1.0 - 1) * 100, 2))
    assert json.loads(r.d["bdiv:board"])["rows"][0]["symbol"] == "AUSDT"


def test_scan_skips_when_latest_closed_bar_is_not_the_new_one(world):
    """응답의 마지막 마감 봉이 신호 봉인데(신호 자료 그대로) 그 봉이 「막 마감」이 아니면(한 회차 묵은 응답) 판정하지 않는다."""
    WK, bc, fetch, now, r, calls, b = world
    assert D.signal(b) is not None                                     # 같은 봉으로 판정하면 신호가 나는 자료

    def stale(sym, iv, limit, start):                                  # 진행 중 봉 없이 신호 봉까지만 = 4시간 전 응답
        return fetch(sym, iv, limit, start)[:-1]
    stat = {"universe": 0, "sig": 0, "syms": [], "board": 0, "failed": 0, "skipped": None}
    WK.scan(None, bc, stale, now + H4, r, D.Params(), 24, stat)
    assert stat["sig"] == 0 and not any(k.startswith("bdiv:sig:") for k in r.d)


def test_board_skips_malformed_signal_values(world):
    """신호 값이 dict 가 아니거나 until 이 숫자가 아니면 그 종목만 건너뛰고 다른 종목은 계속한다."""
    WK, bc, fetch, now, r, calls, b = world
    r.setex("bdiv:sig:XUSDT", 60, "[1, 2]")
    r.setex("bdiv:sig:YUSDT", 60, json.dumps({"until": "abc"}))
    r.setex("bdiv:sig:ZUSDT", 60, "{깨짐")
    r.setex("bdiv:sig:AUSDT", 60, json.dumps({"sig_t": 1, "until": now + 3_600_000}))
    stat = {"board": 0, "failed": 0}
    rows = WK.board(r, fetch, now, D.Params(), stat)
    assert [x["symbol"] for x in rows] == ["AUSDT"] and stat["failed"] == 2


def test_board_drops_expired(world):
    WK, bc, fetch, now, r, calls, b = world
    r.setex("bdiv:sig:OLDUSDT", 60, json.dumps({"sig_t": 1, "until": now - 1}))
    stat = {"board": 0, "failed": 0}
    assert WK.board(r, fetch, now, D.Params(), stat) == [] and calls == []


def test_off_mode_skips(monkeypatch):
    from app.workers import bdiv_watch_worker as WK
    import contextlib
    monkeypatch.setattr(WK, "SessionLocal", lambda: contextlib.nullcontext(None))
    monkeypatch.setattr(WK.W, "_setting", lambda db, k, d: "off" if k == "bdiv_mode" else d)
    monkeypatch.setattr(WK, "_redis", lambda: FakeRedis())
    assert WK.run_bdiv_watch_once("scan")["skipped"] == "off"


def test_params_clamp_bad_settings(monkeypatch):
    from app.workers import bdiv_watch_worker as WK
    vals = {"bdiv_lookback": "999", "bdiv_pullback_pct": "abc", "bdiv_valid_hours": "48"}
    monkeypatch.setattr(WK.W, "_setting", lambda db, k, d: vals.get(k, d))
    p, vh = WK.params(None)
    assert p.lookback == 20 and p.pullback == 0.03 and p.over == 0.15 and vh == 48


def test_api_reads_board(monkeypatch):
    from app.api.v1 import bdiv as A
    r = FakeRedis()
    r.setex("bdiv:board", 60, json.dumps({"at": 5, "rows": [{"symbol": "AUSDT"}]}))
    monkeypatch.setattr("app.core.redis_client.get_redis_client", lambda: r)
    assert A.bdiv_watch(user_id=1) == {"at": 5, "rows": [{"symbol": "AUSDT"}], "last": None, "shadow": {"open": [], "closed": [], "sum": None}}


# ── Gemini 2차 판정 지적 ───────────────────────────────────────────────
def _stat():
    return {"universe": 0, "sig": 0, "syms": [], "board": 0, "failed": 0, "skipped": None}


def test_scan_store_failure_is_per_symbol(world):
    WK, bc, fetch, now, r, calls, b = world

    def boom(k, sec, v):
        raise TimeoutError("redis")
    r.setex = boom
    st = _stat()
    WK.scan(None, bc, fetch, now, r, D.Params(), 24, st)               # 회차가 죽지 않고 그 종목만 실패
    assert st["failed"] == 1 and st["sig"] == 0


def test_scan_skips_already_expired_signal(world):
    WK, bc, fetch, now, r, calls, b = world
    st = _stat()
    WK.scan(None, bc, fetch, now + 2 * 3_600_000, r, D.Params(), 1, st)  # 마감 2시간 14분 뒤 · 유효 1시간 = 이미 만료
    assert st["sig"] == 0 and not any(k.startswith("bdiv:sig:") for k in r.d)


def test_scan_ban_midway_raises_and_board_not_run(world, monkeypatch):
    WK, bc, fetch, now, r, calls, b = world
    with pytest.raises(WK.W.Banned):
        WK.scan(None, bc, fetch, now, r, D.Params(), 24, _stat(), ban_left=lambda: 30)


def test_board_dedupes_keys_and_drops_stale_15m(world):
    WK, bc, fetch, now, r, calls, b = world
    r.setex("bdiv:sig:AUSDT", 60, json.dumps({"sig_t": "7", "until": now + 9 * 3_600_000}))
    r.scan_iter = lambda pat: ["bdiv:sig:AUSDT", "bdiv:sig:AUSDT"]
    rows = WK.board(r, fetch, now, D.Params(), {"board": 0, "failed": 0})
    assert len(rows) == 1 and rows[0]["sig_t"] == 7 and rows[0].get("trigger")
    calls.clear()
    later = WK.board(r, fetch, now + 3_600_000, D.Params(), {"board": 0, "failed": 0})   # 15분봉 응답이 한 시간 묵음
    assert len(later) == 1 and "trigger" not in later[0] and "price" not in later[0]


def test_board_all_reads_failed_keeps_previous(world):
    WK, bc, fetch, now, r, calls, b = world
    r.setex("bdiv:board", 60, json.dumps({"at": 1, "rows": [{"symbol": "OLD"}]}))
    r.setex("bdiv:sig:AUSDT", 60, "{깨짐")
    assert WK.board(r, fetch, now, D.Params(), {"board": 0, "failed": 0}) == []
    assert json.loads(r.d["bdiv:board"])["rows"] == [{"symbol": "OLD"}]


@pytest.mark.parametrize("field, bad", [("h", float("nan")), ("v", float("inf")), ("o", float("nan")), ("c", -1.0), ("l", 0.0)])
def test_signal_rejects_bad_values_anywhere_in_window(field, bad):
    b, _ = series()
    assert D.signal(b) is not None
    b[-20][field] = bad
    assert D.signal(b) is None


def test_trigger15_rejects_nonpositive_closes():
    bars = [dict(t=i, o=1, h=1, l=1, c=c, v=1) for i, c in enumerate([-1.0] * 19 + [2.0])]
    assert D.trigger15(bars) is None


def test_api_drops_nan_values(monkeypatch):
    from app.api.v1 import bdiv as A
    r = FakeRedis()
    r.d["bdiv:board"] = '{"at": 5, "rows": [{"gap_pct": NaN}]}'
    monkeypatch.setattr("app.core.redis_client.get_redis_client", lambda: r)
    assert A.bdiv_watch(user_id=1) == {"at": None, "rows": [], "last": None, "shadow": {"open": [], "closed": [], "sum": None}}


# ── Gemini 3차 판정 지적 ───────────────────────────────────────────────
def test_board_uses_clock_after_15m_boundary(world):
    """scan 이 길어 board 가 15분 경계를 넘긴 뒤 돌면, 그때 시각 기준 진행 중 봉으로 진입 자리를 낸다."""
    WK, bc, fetch, now, r, calls, b = world
    r.setex("bdiv:sig:AUSDT", 60, json.dumps({"sig_t": 1, "until": now + 9 * 3_600_000}))
    later = now + 90_000                                                # 04:14 → 04:15:30 (경계 넘김)

    def fetch_later(sym, iv, limit, start):                              # 거래소는 그때 시각 기준 응답(진행 중 = 04:15 봉)
        k = [dict(t=later // D.M15 * D.M15 - (20 - i) * D.M15, o=1, h=1.0, l=1, c=1.0 + (i % 2) * 0.01, v=1) for i in range(20)]
        return _rows(k, dict(t=later // D.M15 * D.M15, o=1, h=1.0, l=1, c=1.0, v=1))
    rows = WK.board(r, fetch_later, now, D.Params(), {"board": 0, "failed": 0}, clock=lambda: later)
    assert rows[0].get("trigger") and rows[0].get("price") == 1.0


def test_scan_failures_do_not_block_board_expiry(world):
    """scan 중 다른 종목 실패가 있어도, board 가 비면(만료) 빈 표로 갱신한다."""
    WK, bc, fetch, now, r, calls, b = world
    r.setex("bdiv:board", 60, json.dumps({"at": 1, "rows": [{"symbol": "OLDUSDT"}]}))
    r.setex("bdiv:sig:OLDUSDT", 60, json.dumps({"sig_t": 1, "until": now - 1000}))
    st = {"board": 0, "failed": 3}                                       # scan 이 남긴 실패
    assert WK.board(r, fetch, now, D.Params(), st) == []
    assert json.loads(r.d["bdiv:board"])["rows"] == []


def test_board_nan_field_in_one_signal_does_not_block_others(world):
    WK, bc, fetch, now, r, calls, b = world
    r.d["bdiv:sig:BADUSDT"] = '{"sig_t": 1, "until": %d, "rsi": NaN, "peak": Infinity}' % (now + 3_600_000)
    r.setex("bdiv:sig:AUSDT", 60, json.dumps({"sig_t": 2, "until": now + 3_600_000, "rsi": 45.0}))
    rows = WK.board(r, fetch, now, D.Params(), {"board": 0, "failed": 0})
    assert {x["symbol"] for x in rows} == {"AUSDT", "BADUSDT"}
    bad = [x for x in rows if x["symbol"] == "BADUSDT"][0]
    assert bad["rsi"] is None and bad["peak"] is None and "bdiv:board" in r.d


def test_trigger15_huge_values_no_overflow_and_inf_over():
    bars = [dict(t=i, o=1, h=1, l=1, c=c, v=1) for i, c in enumerate([1e200, 2e200] * 10)]
    g = D.trigger15(bars)
    assert g is not None and g["upper"] == pytest.approx(2.5e200) and g["trigger"] == pytest.approx(2.875e200)
    flat = [dict(t=i, o=1, h=1, l=1, c=1.0, v=1) for i in range(20)]
    assert D.trigger15(flat, D.Params(over=float("inf"))) is None


def test_signal_obv_overflow_is_none():
    b, _ = series()
    s0 = D.signal(b)
    win = b[-D.need_bars():]
    pi = [i for i, x in enumerate(win) if x["t"] == s0["peak_t"]][0]
    for i in range(len(win) - 1):
        win[i]["v"] = 1e308 if i in (pi, pi - 1, pi - 2) else win[i]["v"]
    win[-1]["v"] = 5e307
    assert D.signal(b) is None or all(__import__("math").isfinite(v) for v in D.obv(win)[-2:])
