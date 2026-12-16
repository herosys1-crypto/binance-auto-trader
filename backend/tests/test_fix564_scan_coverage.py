"""Fix 564 — 종목 감시 누락 감사(1번 전 종목 판정 대조 · 하루 감사). 주문·요청 없음."""
import json
import random

import pytest

from app.services import pump_flip as PF
from app.services import scan_coverage as C
from app.services import ws_klines as K
from app.workers import pump_flip_worker as W

H4 = C.H4
T0 = 20800 * 86_400_000
P = PF.Params()


def pump_bars(n_flat=150, seed=1, start=T0):
    rnd = random.Random(seed)
    bars, p = [], 1.0
    for k in range(n_flat):
        o, c = p, p * (1 + rnd.uniform(-0.01, 0.01))
        bars.append({"t": start + k * H4, "o": o, "h": max(o, c) * 1.005, "l": min(o, c) * 0.995, "c": c, "v": 1.0})
        p = c
    for k in range(14):
        o, c = p, p * 1.08
        bars.append({"t": start + (n_flat + k) * H4, "o": o, "h": c * 1.01, "l": o * 0.99, "c": c, "v": 1.0})
        p = c
    o, c = p, p * 0.95
    bars.append({"t": start + (n_flat + 14) * H4, "o": o, "h": o * 1.02, "l": c * 0.99, "c": c, "v": 1.0})
    return bars


def flat_bars(n=200, start=T0, seed=2):
    rnd = random.Random(seed)
    out, p = [], 1.0
    for k in range(n):
        o, c = p, p * (1 + rnd.uniform(-0.01, 0.01))
        out.append({"t": start + k * H4, "o": o, "h": max(o, c) * 1.005, "l": min(o, c) * 0.995, "c": c, "v": 1.0})
        p = c
    return out


def _rows(bars):
    return [[b["t"], str(b["o"]), str(b["h"]), str(b["l"]), str(b["c"]), "1", b["t"] + H4 - 1] for b in bars]


# ── 순수 함수 ──
def test_signal_matches_live_worker_process_symbol():
    """1번 워커(process_symbol, REST 200개 = 마감 199 + 진행 중 1)가 신호를 내는 봉 = 감사 함수가 신호를 내는 봉."""
    bars = pump_bars()
    sig_t = bars[-1]["t"]
    live = {"t": sig_t + H4, "o": bars[-1]["c"], "h": bars[-1]["c"], "l": bars[-1]["c"], "c": bars[-1]["c"]}
    now = sig_t + H4 + 60_000

    def fetch(sym, iv, limit, start):
        assert iv == "4h"
        return _rows((bars + [live])[-limit:])
    st, evs = W.process_symbol("ABCUSDT", {"mode": "IDLE", "last4": sig_t - H4}, fetch, now, P)
    live_sig = [e["t"] for e in evs if e["type"] == "signal"]
    assert live_sig == [sig_t]
    assert C.pf_signal_times(bars, P, sig_t, sig_t) == [sig_t]


def test_no_signal_on_flat():
    b = flat_bars()
    assert C.pf_signal_times(b, P, b[0]["t"], b[-1]["t"]) == []


def test_classify_cases():
    t = T0 + 500 * H4
    rec = {"AUSDT": [t], "BUSDT": [t - 3 * 86_400_000]}
    assert C.classify("AUSDT", t, rec, P) == "seen"
    assert C.classify("BUSDT", t, rec, P) == "cooldown"                      # 3일 전 신호 · 쉬는 10일 안
    assert C.classify("CUSDT", t, rec, P) == "missed"
    assert C.classify("CUSDT", t, rec, P, {"mode": "SHORT", "sig_t": t - 15 * 86_400_000}, realtime=True) == "cooldown"   # 보유 중
    assert C.classify("CUSDT", t, rec, P, {"mode": "IDLE", "last_sig_t": t - 2 * 86_400_000}, realtime=True) == "cooldown"
    # 하루 감사(realtime=False)는 지금 상태를 쓰지 않는다 — 보유는 DB 기록(busy)으로만
    assert C.classify("CUSDT", t, rec, P, {"mode": "SHORT", "sig_t": t - 15 * 86_400_000}) == "missed"
    assert C.classify("CUSDT", t, rec, P, busy=True) == "cooldown"
    assert C.classify("CUSDT", t, rec, P, {"mode": "IDLE", "last4": t - H4}, watched=True, realtime=True) == "pending"
    assert C.classify("CUSDT", t, rec, P, {"mode": "IDLE", "last4": t}, watched=True, realtime=True) == "missed"
    assert C.classify("CUSDT", t, rec, P, None, watched=True, realtime=True) == "pending"
    assert C.classify("CUSDT", t, rec, P, None, watched=True, realtime=False) == "missed"


def test_recorded_from_skips_broken():
    assert C.recorded_from([{"sym": "A", "t": 1}, {"sym": "A"}, {"t": 3}, {"sym": "B", "t": "x"}, {"sym": "A", "t": "2"}]) == {"A": [1, 2]}


def test_shadow_health_sums():
    h = C.shadow_health({"vsw": {"runs": "2", "sampled": "40", "bar_diff": "1"}, "vsh": {"sig_diff": 2}})
    assert h["tot"]["sampled"] == 40 and h["bad"] == 3 and h["per"]["vsh"]["sig_diff"] == 2


# ── 워커 ──
class FakeRedis:
    def __init__(self):
        self.kv, self.lists, self.hashes = {}, {}, {}

    def get(self, k): return self.kv.get(k)
    def setex(self, k, ttl, v): self.kv[k] = v
    def exists(self, k): return 1 if k in self.kv else 0
    def scan_iter(self, pat, count=None):
        pre = pat.rstrip("*")
        return [k for k in list(self.kv) if k.startswith(pre)]
    def lrange(self, k, a, b): return list(self.lists.get(k, []))
    def lpush(self, k, v): self.lists.setdefault(k, []).insert(0, v)
    def ltrim(self, k, a, b): self.lists[k] = self.lists.get(k, [])[a:b + 1]
    def hgetall(self, k): return self.hashes.get(k, {})


@pytest.fixture()
def env(monkeypatch):
    from app.services.kline_store import RedisKlineStore
    import app.services.pump_flip_live as PL
    import app.workers.scan_coverage_worker as SW
    fr = FakeRedis()
    sent = []
    sets = {}
    monkeypatch.setattr(SW, "_r", lambda: fr)
    monkeypatch.setattr(SW, "SessionLocal", lambda: type("S", (), {"__enter__": lambda s: s, "__exit__": lambda s, *a: False})())
    monkeypatch.setattr(W, "_setting", lambda db, k, d: sets.get(k, d))
    monkeypatch.setattr(PL, "non_coin_symbols", lambda db, syms: {s for s in syms if s == "STOCKUSDT"})
    monkeypatch.setattr(SW, "_send", lambda db, body: sent.append(body))
    store = RedisKlineStore("ws", frozenset({"4h"}), client=lambda: fr)
    monkeypatch.setattr(SW, "_store", lambda: store)
    coins = {"v": None}
    monkeypatch.setattr(SW, "_exchange_coins", lambda: coins["v"])
    monkeypatch.setattr(SW, "_busy", lambda db, sym, t: False)            # DB 없음 — 기본은 「그 시각 보유 없음」
    return {"r": fr, "sent": sent, "sets": sets, "store": store, "SW": SW, "coins": coins}


def _put(env, sym, bars):
    env["store"].save(sym, "4h", K.pack(bars))


def test_realtime_flags_missed_outside_watch(env):
    pb = pump_bars(n_flat=250)
    sig_t = pb[-1]["t"]
    now = sig_t + H4 + 35 * 60_000
    _put(env, "PUMPUSDT", pb)
    _put(env, "FLATUSDT", flat_bars(len(pb)))
    _put(env, "STOCKUSDT", pump_bars(n_flat=250, seed=9))           # 주식형 = 1번도 안 봄 → 감사도 제외
    st = env["SW"].run_scan_realtime_once(now)
    assert st["symbols"] == 2 and st["signals"] == 1 and st["missed"] == 1 and st["list"][0]["sym"] == "PUMPUSDT"
    assert len(env["sent"]) == 1 and "PUMPUSDT" in env["sent"][0] and env["r"].lists["scan:pf_all:miss"]


def test_realtime_seen_and_pending(env):
    pb = pump_bars(n_flat=250)
    sig_t = pb[-1]["t"]
    now = sig_t + H4 + 35 * 60_000
    _put(env, "PUMPUSDT", pb)
    env["r"].lists["pumpflip:signals"] = [json.dumps({"sym": "PUMPUSDT", "t": sig_t, "type": "signal"})]
    st = env["SW"].run_scan_realtime_once(now)
    assert st["seen"] == 1 and st["missed"] == 0 and not env["sent"]
    env["r"].lists["pumpflip:signals"] = []
    env["r"].kv[W._k_arm("PUMPUSDT")] = "1"                              # 무장됐는데 1번이 아직 처리 안 함
    st = env["SW"].run_scan_realtime_once(now)
    assert st["pending"] == 1 and not env["sent"]


def test_stale_store_counted_not_judged(env):
    pb = pump_bars(n_flat=250)
    now = pb[-1]["t"] + 2 * H4 + 60_000                                   # 저장소가 한 봉 늦음
    _put(env, "PUMPUSDT", pb)
    st = env["SW"].run_scan_realtime_once(now)
    assert st["stale"] == 1 and st["signals"] == 0


def test_daily_audit_writes_and_alerts_only_when_bad(env):
    day0 = T0 + 400 * 86_400_000
    pb = pump_bars(n_flat=200, start=day0 - 200 * H4 - 14 * H4 + 2 * H4)  # 신호 봉 = 어제 08:00 무렵
    tail = flat_bars(10, start=pb[-1]["t"] + H4)
    allb = pb + tail
    now = day0 + 86_400_000 + 10 * 60_000                                 # 오늘 00:10 UTC → 어제 = day0
    allb = [b for b in allb if b["t"] + H4 <= now]
    sig_t = pb[-1]["t"]
    assert day0 <= sig_t <= day0 + 86_400_000 - H4
    _put(env, "PUMPUSDT", allb)
    env["coins"]["v"] = ["PUMPUSDT"]
    env["r"].kv["wsk:last"] = json.dumps({"at": now - 30_000, "connected": 3, "conns": 3})
    env["r"].lists["pumpflip:signals"] = [json.dumps({"sym": "PUMPUSDT", "t": sig_t})]
    a = env["SW"].run_scan_audit_once(now)
    assert a["pf"]["seen"] == 1 and a["pf"]["missed"] == 0 and not a["store_bad"] and not env["sent"]
    assert "scan:audit:last" in env["r"].kv and "1번 기록 1" in a["line"] and "✅" in a["line"]
    assert env["SW"].audit_line(now + 10 * 60_000) == a["line"]
    env["r"].lists["pumpflip:signals"] = []
    env["r"].hashes[f"scan:cmp:vsw:{a['day']}"] = {"sampled": "20", "bar_diff": "1"}
    a2 = env["SW"].run_scan_audit_once(now)
    assert a2["pf"]["missed"] == 1 and len(env["sent"]) == 1 and "놓침 PUMPUSDT" in env["sent"][0] and "vsw: 봉 다름 1" in env["sent"][0]


def test_audit_line_only_for_yesterday(env):
    env["r"].kv["scan:audit:last"] = json.dumps({"day": "2000-01-01", "line": "x"})
    assert env["SW"].audit_line(T0) is None


def test_off_switch(env):
    env["sets"]["scan_audit_mode"] = "off"
    assert env["SW"].run_scan_realtime_once(T0)["skipped"] == "off"
    assert env["SW"].run_scan_audit_once(T0)["skipped"] == "off"


def test_no_order_imports_and_scheduled():
    import inspect
    import app.workers.scan_coverage_worker as SW
    src = inspect.getsource(SW)
    for bad in ("execution_service", "create_surge_position", "place_order", "api_key=decrypt", "get_klines"):
        assert bad not in src
    sch = open(W.__file__.replace("pump_flip_worker.py", "scheduler_runner.py"), encoding="utf-8").read()
    assert 'guarded_job("scan_realtime"' in sch and 'guarded_job("scan_audit"' in sch


def test_report_prepends_audit_line(monkeypatch):
    import app.workers.pump_flip_daily_report_worker as RW
    import app.workers.scan_coverage_worker as SW
    src = open(RW.__file__, encoding="utf-8").read()
    assert "audit_line(now_ms)" in src
    monkeypatch.setattr(SW, "audit_line", lambda now: "🔎 감사 줄")
    sent = []

    class S:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def execute(self, q): return type("X", (), {"scalars": lambda s: type("Y", (), {"all": lambda s: []})()})()
    monkeypatch.setattr(RW, "SessionLocal", lambda: S())
    monkeypatch.setattr(W, "_setting", lambda db, k, d: d)
    import app.services.notification_service as N
    monkeypatch.setattr(N, "NotificationService", lambda db: type("N", (), {"send_system_alert": lambda s, title, body: sent.append(body)})())
    RW.run_pump_flip_daily_report_once(T0)
    assert sent and sent[0].startswith("🔎 감사 줄\n")


def test_exchange_universe_counts_missing_and_alerts(env):
    pb = pump_bars(n_flat=250)
    now = pb[-1]["t"] + H4 + 35 * 60_000
    _put(env, "PUMPUSDT", pb)
    env["coins"]["v"] = ["PUMPUSDT", "GONEUSDT"]                        # 거래소엔 있는데 저장소에 없음
    st = env["SW"].run_scan_realtime_once(now)
    assert st["universe_src"] == "exchange" and st["symbols"] == 2 and st["missing"] == 1 and "GONEUSDT:missing" in st["gap_syms"]


def test_young_listing_judged_with_short_history(env):
    pb = pump_bars(n_flat=60)                                             # 75봉뿐(새 상장) — 1번도 받은 만큼으로 판정
    now = pb[-1]["t"] + H4 + 35 * 60_000
    _put(env, "NEWUSDT", pb)
    st = env["SW"].run_scan_realtime_once(now)
    assert st["stale"] == 0 and st["signals"] == C.pf_signal_times(pb, P, pb[-1]["t"], pb[-1]["t"]).__len__()


def test_pending_rechecked_next_run_becomes_missed(env):
    pb = pump_bars(n_flat=250)
    sig_t = pb[-1]["t"]
    _put(env, "PUMPUSDT", pb)
    env["r"].kv[W._k_arm("PUMPUSDT")] = "1"
    st = env["SW"].run_scan_realtime_once(sig_t + H4 + 35 * 60_000)
    assert st["pending"] == 1 and not env["sent"]
    nxt = pb + flat_bars(1, start=sig_t + H4)
    _put(env, "PUMPUSDT", nxt)
    st2 = env["SW"].run_scan_realtime_once(sig_t + 2 * H4 + 35 * 60_000)
    assert st2["late_missed"] == 1 and len(env["sent"]) == 1 and "다음 회차에도 기록 없음" in env["sent"][0]


def test_pending_resolved_when_recorded(env):
    pb = pump_bars(n_flat=250)
    sig_t = pb[-1]["t"]
    _put(env, "PUMPUSDT", pb)
    env["r"].kv[W._k_arm("PUMPUSDT")] = "1"
    env["SW"].run_scan_realtime_once(sig_t + H4 + 35 * 60_000)
    env["r"].lists["pumpflip:signals"] = [json.dumps({"sym": "PUMPUSDT", "t": sig_t})]
    _put(env, "PUMPUSDT", pb + flat_bars(1, start=sig_t + H4))
    st2 = env["SW"].run_scan_realtime_once(sig_t + 2 * H4 + 35 * 60_000)
    assert st2["late_missed"] == 0 and not env["sent"]


def test_daily_any_stale_is_incomplete(env):
    day0 = T0 + 400 * 86_400_000
    now = day0 + 86_400_000 + 10 * 60_000
    good = [b for b in flat_bars(300, start=day0 + 86_400_000 - 300 * H4) if b["t"] + H4 <= now]
    _put(env, "OKUSDT", good)
    _put(env, "LATEUSDT", good[:-1])
    env["r"].kv["wsk:last"] = json.dumps({"at": now - 30_000, "connected": 3, "conns": 3})
    a = env["SW"].run_scan_audit_once(now)
    assert a["pf"]["stale"] == 1 and a["store_bad"] and "⚠️" in a["line"] and "판정 못 함 1" in a["line"] and len(env["sent"]) == 1


def test_universe_fallback_marks_incomplete(env):
    day0 = T0 + 400 * 86_400_000
    now = day0 + 86_400_000 + 10 * 60_000
    good = [b for b in flat_bars(300, start=day0 + 86_400_000 - 300 * H4) if b["t"] + H4 <= now]
    _put(env, "OKUSDT", good)
    env["r"].kv["wsk:last"] = json.dumps({"at": now - 30_000, "connected": 3, "conns": 3})
    a = env["SW"].run_scan_audit_once(now)                               # coins = None → 저장소 키
    assert a["pf"]["universe_src"] == "store" and a["store_bad"] and "저장소 키" in a["line"] and len(env["sent"]) == 1


def test_busy_unknown_not_reported_as_missed(env, monkeypatch):
    day0 = T0 + 400 * 86_400_000
    pb = pump_bars(n_flat=200, start=day0 - 200 * H4 - 14 * H4 + 2 * H4)
    now = day0 + 86_400_000 + 10 * 60_000
    allb = [b for b in pb + flat_bars(10, start=pb[-1]["t"] + H4) if b["t"] + H4 <= now]
    _put(env, "PUMPUSDT", allb)
    env["coins"]["v"] = ["PUMPUSDT"]
    env["r"].kv["wsk:last"] = json.dumps({"at": now - 30_000, "connected": 3, "conns": 3})
    monkeypatch.setattr(env["SW"], "_busy", lambda db, sym, t: None)
    a = env["SW"].run_scan_audit_once(now)
    assert a["pf"]["missed"] == 0 and a["pf"]["unknown"] == 1 and a["store_bad"]


def test_same_bar_rerun_keeps_pending(env):
    pb = pump_bars(n_flat=250)
    sig_t = pb[-1]["t"]
    _put(env, "PUMPUSDT", pb)
    env["r"].kv[W._k_arm("PUMPUSDT")] = "1"
    now = sig_t + H4 + 35 * 60_000
    env["SW"].run_scan_realtime_once(now)
    env["store"].save("PUMPUSDT", "4h", K.pack(pb[:-1]))                 # 같은 봉 재실행 때 저장소가 늦어 판정에서 빠짐
    env["SW"].run_scan_realtime_once(now + 60_000)
    assert json.loads(env["r"].kv["scan:pf_all:pending"]) == [{"sym": "PUMPUSDT", "t": sig_t}]


def test_realtime_alert_capped(env, monkeypatch):
    pb = pump_bars(n_flat=250)
    now = pb[-1]["t"] + H4 + 35 * 60_000
    names = [f"P{i}USDT" for i in range(70)]
    for n in names:
        _put(env, n, pb)
    st = env["SW"].run_scan_realtime_once(now)
    assert st["missed"] == 70 and len(env["sent"]) == 1
    assert len(env["sent"][0]) < 4096 and "외 50건" in env["sent"][0]


def test_corrupt_store_entry_does_not_stop_audit(env):
    pb = pump_bars(n_flat=250)
    now = pb[-1]["t"] + H4 + 35 * 60_000
    _put(env, "PUMPUSDT", pb)
    env["r"].kv["kc:ws:4h:BADUSDT"] = b"\x00garbage"
    env["coins"]["v"] = ["PUMPUSDT", "BADUSDT"]
    import app.services.ws_klines as KK
    orig = KK.unpack
    def bad(raw):
        if raw == b"\x00garbage":
            raise ValueError("broken")
        return orig(raw)
    import pytest as _p
    mp = _p.MonkeyPatch(); mp.setattr(KK, "unpack", bad)
    try:
        st = env["SW"].run_scan_realtime_once(now)
    finally:
        mp.undo()
    assert st["skipped"] is None and st["stale"] + st["missing"] == 1 and st["missed"] == 1   # 깨진 값 = 저장소가 None 으로 돌려 「없음」


def test_job_failure_alerts(env, monkeypatch):
    monkeypatch.setattr(env["SW"], "check", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    st = env["SW"].run_scan_realtime_once(T0)
    assert st["skipped"] == "error:RuntimeError" and env["sent"] and "실패" in env["sent"][-1]
