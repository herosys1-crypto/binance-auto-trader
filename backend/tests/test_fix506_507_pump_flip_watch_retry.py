"""Fix 506 감시 후보 표 · Fix 507 4H 마감 직후 재시도 (2026-12-02 사장님 「A, B 둘 다 개발해줘」)."""
import json

from app.services import pump_flip as PF
from app.workers import pump_flip_worker as W
from tests.test_pump_flip import H4, T0, _bar, _rows, pump_series


# ─────────── A. near_signal ───────────
def test_near_signal_matches_peak_conditions():
    b = PF.indicators(pump_series())
    i = len(b) - 1
    assert PF.is_peak_signal(b, i, PF.Params())
    n = PF.near_signal(b[:i], PF.Params())           # 신호 봉 바로 전 시점에 보던 값
    assert n["rise"] >= 2.0 and n["width"] >= 1.0 and n["rsi3"] >= 80 and n["near_high"] is True and n["met"] == 4


def test_near_signal_property_numeric_conditions_necessary():
    """정점 신호가 난 봉이면 그 직전 시점의 숫자 조건 3개(48h 상승·볼밴 폭·RSI6)는 반드시 충족으로 보였어야 한다."""
    p = PF.Params()
    for step in (1.05, 1.07, 1.09, 1.12):
        for pump_n in (10, 14, 18):
            b = PF.indicators(pump_series(pump_n=pump_n, step=step))
            for i in range(43, len(b)):
                if PF.is_peak_signal(b, i, p):
                    n = PF.near_signal(b[:i], p)
                    assert n["rise"] is not None and n["met"] >= 3, (step, pump_n, i, n)


def test_near_signal_flat_and_short_inputs():
    flat = PF.indicators([_bar(i, 1, 1.001, 0.999, 1) for i in range(100)])
    n = PF.near_signal(flat, PF.Params())
    assert n["met"] <= 2 and n["rise"] == 1.0
    assert PF.near_signal([], PF.Params())["met"] == 0
    short = PF.indicators([_bar(i, 1, 1, 1, 1) for i in range(10)])
    assert PF.near_signal(short, PF.Params())["rise"] is None
    bad = [dict(x, rsi6=None, mb=0) for x in flat]   # None 지표·0 나눗셈
    assert PF.near_signal(bad, PF.Params())["width"] is None


def test_process_symbol_info_does_not_change_decision():
    bars = pump_series()
    now = bars[-1]["t"] + H4 + 60_000
    fetch = lambda s, iv, n, st=None: _rows(bars) if iv == "4h" else []
    a = W.process_symbol("XUSDT", {}, fetch, now, PF.Params())
    info: dict = {}
    b = W.process_symbol("XUSDT", {}, fetch, now, PF.Params(), info)
    assert a == b and info["c"] == bars[-1]["c"] and "met" in info["near"]
    info2: dict = {}
    W.process_symbol("XUSDT", dict(a[0]), fetch, now, PF.Params(), info2)   # 같은 봉 다시 = 4H 계산 안 함 → 안 채움
    assert info2 == {}


def test_build_board_rows_and_order():
    now = T0 + 10 * H4 + 60_000
    rows = [
        {"sym": "IDLEA", "st": {"mode": "IDLE"}, "near": {"met": 2}, "chg24": 40.0, "arm_left_s": 7200},
        {"sym": "IDLEB", "st": {"mode": "IDLE"}, "near": {"met": 4}, "chg24": 31.0, "arm_left_s": 3600},
        {"sym": "WAT", "st": {"mode": "WATCH", "hi7": 2.0, "bars": 3, "prior": False, "sig_t": T0}, "c": 1.6, "near": {"met": 1}},
        {"sym": "WAT2", "st": {"mode": "WATCH", "hi7": 2.0, "bars": 20, "prior": True}, "c": 2.5},
        {"sym": "POS", "st": {"mode": "SHORT", "entry": 1.0, "sl": 1.2, "tp": 0.875, "entry_t": T0}},
        {"sym": "COOL", "st": {"mode": "IDLE", "last_sig_t": now - H4}},
    ]
    bd = W.build_board(rows, now, PF.Params())
    assert [r["sym"] for r in bd["rows"]] == ["POS", "WAT", "WAT2", "IDLEB", "IDLEA", "COOL"]
    r = {x["sym"]: x for x in bd["rows"]}
    assert r["WAT"]["watch"]["short_left"] == 9 and r["WAT"]["watch"]["long_gap_pct"] == 25.0
    assert r["WAT2"]["watch"]["short_left"] is None and r["WAT2"]["watch"]["long_gap_pct"] == -20.0
    assert r["POS"]["pos"]["side"] == "SHORT" and r["COOL"]["cooldown"] is True and r["IDLEA"]["arm_left_h"] == 2.0
    assert bd["next4"] == T0 + 11 * H4
    json.dumps(bd)
    s = W.board_summary(bd)
    assert "감시 6종목" in s and "보유 1(POS)" in s and "대기 2(WAT, WAT2)" in s and "조건 4/4 1(IDLEB)" in s
    assert W.board_summary(None) is None and W.board_summary({"rows": "x"}) is None


# ─────────── B. 재시도 ───────────
def test_pending_4h():
    now = T0 + 10 * H4 + 5 * 60_000
    assert W.pending_4h({}, now) and W.pending_4h({"last4": T0 + 8 * H4}, now)
    assert not W.pending_4h({"last4": T0 + 9 * H4}, now)


class FakeRedis:
    def __init__(self):
        self.d, self.ttls = {}, {}

    def set(self, k, v, nx=False, ex=None):
        if nx and k in self.d:
            return None
        self.d[k] = v
        self.ttls[k] = ex
        return True

    def setex(self, k, ttl, v):
        self.d[k] = v
        self.ttls[k] = ttl

    def get(self, k):
        return self.d.get(k)

    def delete(self, k):
        self.d.pop(k, None)

    def pttl(self, k):
        left = self.ttl(k)
        return left * 1000 if left > 0 else left

    def ttl(self, k):
        return self.ttls.get(k) or -2

    def incr(self, k):
        self.d[k] = int(self.d.get(k, 0)) + 1
        return self.d[k]

    def scan_iter(self, pat):
        pre = pat.rstrip("*")
        return [k for k in list(self.d) if k.startswith(pre)]

    def lpush(self, k, v):
        self.d.setdefault(k, []).insert(0, v)

    def ltrim(self, k, a, b):
        self.d[k] = self.d.get(k, [])[a:b + 1]


class _DB:
    def commit(self): pass
    def __enter__(self): return self
    def __exit__(self, *a): return False


def _env(monkeypatch, now, bars, calls):
    import app.integrations.binance.client as C
    r = FakeRedis()
    monkeypatch.setattr(W, "get_redis_client", lambda: r)
    monkeypatch.setattr(W, "SessionLocal", lambda: _DB())
    monkeypatch.setattr(W, "_setting", lambda db, k, d: "shadow" if k == "pumpflip_mode" else d)
    monkeypatch.setattr(W, "_params", lambda db: PF.Params())
    monkeypatch.setattr(W, "_now_ms", lambda: now)
    monkeypatch.setattr(W, "_record", lambda db, sym, ev, mode: None)
    monkeypatch.setattr(C, "get_ip_ban_remaining_sec", lambda: 0)
    monkeypatch.setattr("app.services.pump_flip_live.non_coin_symbols", lambda db, syms: set())       # Fix 550 은 test_fix550 에서

    class BC:
        def __init__(self, **kw): pass
        def get_24hr_ticker(self, symbol=None):
            calls.append(("ticker", symbol))
            return []
        def get_klines(self, symbol, interval, limit, start_time=None):
            calls.append((symbol, interval))
            return _rows(bars) if interval == "4h" else []
    monkeypatch.setattr(C, "BinanceClient", BC)
    return r


def test_retry_only_pending_symbols_no_ticker(monkeypatch):
    bars = pump_series()
    close = bars[-1]["t"] + H4
    now = close + 4 * 60_000
    calls: list = []
    r = _env(monkeypatch, now, bars, calls)
    r.setex("pumpflip:arm:DONEUSDT", 3600, "1")
    r.setex("pumpflip:state:DONEUSDT", 3600, json.dumps({"mode": "IDLE", "last4": bars[-1]["t"]}))   # :01 이 이미 처리
    r.setex("pumpflip:arm:MISSUSDT", 3600, "1")
    r.setex("pumpflip:state:MISSUSDT", 3600, json.dumps({"mode": "IDLE", "last4": bars[-2]["t"]}))   # :01 을 놓침
    stat = W.run_pump_flip_once(retry=True)
    assert ("ticker", None) not in calls and {c[0] for c in calls} == {"MISSUSDT"}
    assert stat["active"] == 1 and json.loads(r.get("pumpflip:state:MISSUSDT"))["last4"] == bars[-1]["t"]
    assert json.loads(r.get("pumpflip:last_retry"))["retry"] is True and r.get("pumpflip:last") is None
    assert r.get("pumpflip:running") is None                                                         # 잠금 풀림
    calls.clear()
    W.run_pump_flip_once(retry=True)                                                                 # 두 번째(:08) = 요청 0
    assert calls == []


def test_retry_outside_window_and_locked(monkeypatch):
    bars = pump_series()
    close = bars[-1]["t"] + H4
    calls: list = []
    r = _env(monkeypatch, close + 20 * 60_000, bars, calls)
    r.setex("pumpflip:arm:MISSUSDT", 3600, "1")
    assert W.run_pump_flip_once(retry=True)["skipped"] == "window" and calls == []
    monkeypatch.setattr(W, "_now_ms", lambda: close + 4 * 60_000)
    r.set("pumpflip:running", "other", nx=True, ex=600)                                              # 정상 회차가 도는 중
    assert W.run_pump_flip_once(retry=True)["skipped"] == "locked" and calls == []
    assert r.get("pumpflip:running") == "other"                                                      # 남의 잠금은 안 지움


def test_release_only_own_token():
    r = FakeRedis()
    r.set(W.RUN_LOCK, "mine", nx=True, ex=10)
    W._release(r, "theirs")
    assert r.get(W.RUN_LOCK) == "mine"
    W._release(r, "mine")
    assert r.get(W.RUN_LOCK) is None


def test_main_run_writes_board_and_near(monkeypatch):
    bars = pump_series()
    now = bars[-1]["t"] + H4 + 60_000
    calls: list = []
    r = _env(monkeypatch, now, bars, calls)
    monkeypatch.setattr(W, "MAIN_LOCK_WAIT_S", 0)
    r.setex("pumpflip:arm:XUSDT", 3600, "1")
    stat = W.run_pump_flip_once()
    assert ("ticker", None) in calls and stat["active"] == 1
    bd = json.loads(r.get("pumpflip:watch"))
    assert [x["sym"] for x in bd["rows"]] == ["XUSDT"] and bd["rows"][0]["mode"] == "WATCH"
    assert json.loads(r.get("pumpflip:near:XUSDT"))["near"]["met"] >= 0


def test_retry_job_schedule_is_utc_4h():
    src = open("app/workers/scheduler_runner.py", encoding="utf-8").read()
    assert 'guarded_job("pump_flip_4h_retry"' in src
    assert 'CronTrigger(hour="0,4,8,12,16,20", minute="4,8", timezone="UTC")' in src


def test_scheduler_job_ids_are_unique():
    """Fix 574: 같은 id 로 두 번 등록하면 뒤엣것이 앞엣것을 조용히 지운다(replace_existing) — 4H 마감 재시도가 Fix 549 뒤로 한 번도 돌지 않았다."""
    import re
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "app/workers/scheduler_runner.py").read_text(encoding="utf-8")
    code = "\n".join(x for x in src.splitlines() if not x.lstrip().startswith("#"))
    for pat in (r'\bid="([^"]+)"', r'guarded_job\("([^"]+)"'):
        ids = re.findall(pat, code)
        assert len(ids) > 50 and sorted(ids) == sorted(set(ids)), {i for i in ids if ids.count(i) > 1}
