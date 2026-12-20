"""Fix 509 급등 정점 1시간봉·일봉 그림자 가족 — 판정 tf_ms · 한 종목 처리 · 회차(주문 없음·차단·쉬는 시간) · 기록 mode."""
import json

from app.services import pump_flip as PF
from app.workers import pump_flip_tf_worker as T
from app.workers import pump_flip_worker as W
from tests.test_fix506_507_pump_flip_watch_retry import FakeRedis, _DB
from tests.test_pump_flip import pump_series

H1, H4, D1, M15 = 3_600_000, 4 * 3_600_000, 86_400_000, 15 * 60_000


def _retime(bars, tf, t0):
    return [{**b, "t": t0 + i * tf} for i, b in enumerate(bars)]


def _rows(bars, tf):
    """거래소 응답 모양 — 끝에 진행 중 봉 — 있어야 마지막 마감 봉이 확정(Fix 582)."""
    last = bars[-1]
    return [[b["t"], b["o"], b["h"], b["l"], b["c"], 0, b["t"] + tf - 1, 0]
            for b in bars + [{"t": last["t"] + tf, **{k: last["c"] for k in "ohlc"}}]]


def _walk_to_short(bars, tf, p):
    """신호 뒤 천천히 내려가는 봉을 붙여 SHORT 진입 사건이 날 때까지 (test_pump_flip 과 같은 모양)."""
    st, evs = PF.new_state(), []
    b = PF.indicators(bars)
    st, ev = PF.on_4h_close(st, b, p, tf_ms=tf)
    evs += ev
    k = 0
    while st["mode"] == "WATCH" and k < 12:
        c = bars[-1]["c"]
        n = bars[-1]["c"] * 0.97
        bars = bars + [{"t": bars[-1]["t"] + tf, "o": c, "h": c * 1.002, "l": n * 0.998, "c": n}]
        st, ev = PF.on_4h_close(st, PF.indicators(bars), p, tf_ms=tf)
        evs += ev
        k += 1
    return st, evs, bars


def test_tf_ms_default_is_4h_and_entry_time_follows_tf():
    p = PF.Params()
    base = pump_series()
    st4, ev4, b4 = _walk_to_short(base, H4, p)
    o4 = [e for e in ev4 if e["type"] == "open"][0]
    assert o4["t"] == b4[-1]["t"] + H4
    # 기본 인자 = 명시 4H 와 완전히 같다
    b = PF.indicators(base)
    assert PF.on_4h_close(PF.new_state(), b, p) == PF.on_4h_close(PF.new_state(), b, p, tf_ms=H4)
    t0 = 1_760_000_000_000 // H1 * H1
    st1, ev1, b1 = _walk_to_short(_retime(base, H1, t0), H1, p)
    o1 = [e for e in ev1 if e["type"] == "open"][0]
    assert o1["side"] == o4["side"] == "SHORT" and o1["t"] == b1[-1]["t"] + H1 and st1["entry_t"] == o1["t"]
    assert abs(o1["price"] - o4["price"]) < 1e-12                       # 같은 모양이면 같은 판정 (봉 수 기준)


def test_params_family_defaults_and_override():
    assert T.params_of(T.FAMS["1h"], "").rise48 == 1.5
    assert T.params_of(T.FAMS["1d"], "").rise48 == 2.0
    assert T.params_of(T.FAMS["1h"], '{"rise48": 1.8, "leverage": 10}').rise48 == 1.8
    assert T.params_of(T.FAMS["1h"], '{"rise48": 1.8}').leverage == 2   # 레버리지는 고정
    assert T.params_of(T.FAMS["1h"], "{broken").rise48 == 1.5
    assert T.params_of(T.FAMS["1d"], "[1,2]") == PF.Params(long_max_brk=0.08)   # Fix 512 일봉 기본(dip 대신 brk)


def test_quiet_and_pending():
    d = T.FAMS["1d"]
    day = 1_760_000_000_000 // D1 * D1
    assert T.in_quiet(d, day + 30 * 60_000) and not T.in_quiet(d, day + H1) and not T.in_quiet(d, day - 60_000)
    assert not T.in_quiet(T.FAMS["1h"], day + 60_000)
    assert T.pending({}, day + H1, D1) and not T.pending({"lastb": day - D1}, day + H1, D1)
    assert T.pending({"lastb": day - 2 * D1}, day + H1, D1)


def test_process_symbol_1h_first_seen_then_backlog_in_order():
    fam = T.FAMS["1h"]
    p = T.params_of(fam, "")
    t0 = 1_760_000_000_000 // H1 * H1
    bars = _retime(pump_series(), H1, t0)
    now = bars[-1]["t"] + H1 + 6 * 60_000
    calls = []

    def fetch(sym, iv, limit, start):
        calls.append(iv)
        return _rows(bars, H1) if iv == "1h" else []
    st, ev = T.process_symbol("X", PF.new_state(), fetch, now, p, fam)
    assert st["mode"] == "WATCH" and st["lastb"] == bars[-1]["t"] and calls == ["1h"]
    assert ev[0]["type"] == "signal"
    calls.clear()
    st2, ev2 = T.process_symbol("X", st, fetch, now + 10 * 60_000, p, fam)   # 새 봉 없음 → 요청 0
    assert calls == [] and st2 == st and ev2 == []
    stale = T.process_symbol("X", PF.new_state(), lambda *a: _rows(bars[:-1], H1), now, p, fam)[0]
    assert stale["lastb"] == 0                                               # 최신 봉이 안 오면 판정 미룸


def test_process_symbol_open_then_15m_exit_after_entry_only():
    fam = T.FAMS["1h"]
    p = PF.Params()
    t0 = 1_760_000_000_000 // H1 * H1
    st, ev, bars = _walk_to_short(_retime(pump_series(), H1, t0), H1, p)
    assert st["mode"] == "SHORT"
    entry_t, tp = st["entry_t"], st["tp"]
    st = {**st, "lastb": bars[-1]["t"], "last15": entry_t - M15}
    m15 = [{"t": entry_t + k * M15, "o": tp * 1.01, "h": tp * 1.02, "l": tp * (0.99 if k == 2 else 1.005), "c": tp * 1.01}
           for k in range(4)]
    now = entry_t + 4 * M15 + 60_000

    def fetch(sym, iv, limit, start):
        return [[b["t"], b["o"], b["h"], b["l"], b["c"], 0, b["t"] + M15 - 1, 0] for b in m15] if iv == "15m" else []
    st2, ev2 = T.process_symbol("X", st, fetch, now, p, fam)
    cl = [e for e in ev2 if e["type"] == "close"]
    assert len(cl) == 1 and cl[0]["why"] == "익절" and cl[0]["t"] == entry_t + 3 * M15 and st2["mode"] == "IDLE"


def _env(monkeypatch, now, bars_by_iv, calls, mode="shadow", ban=0, universe=None):
    import app.integrations.binance.client as C
    r = FakeRedis()
    recorded = []
    monkeypatch.setattr(T, "get_redis_client", lambda: r)
    monkeypatch.setattr(T, "SessionLocal", lambda: _DB())
    monkeypatch.setattr(W, "_setting", lambda db, k, d: mode if k.endswith("_mode") else d)
    monkeypatch.setattr(W, "_now_ms", lambda: now)
    monkeypatch.setattr(W, "_record", lambda db, sym, ev, m: recorded.append((sym, ev["type"], m)) or None)
    monkeypatch.setattr(C, "get_ip_ban_remaining_sec", lambda: ban)

    class BC:
        def __init__(self, **kw): pass
        def get_24hr_ticker(self, symbol=None):
            calls.append(("ticker",))
            return [{"symbol": "XUSDT", "priceChangePercent": "45", "highPrice": "2", "lowPrice": "1"}]
        def get_exchange_info(self):
            calls.append(("info",))
            return {"symbols": [{"symbol": s, "quoteAsset": "USDT", "contractType": "PERPETUAL", "status": "TRADING"}
                                for s in (universe or ["XUSDT"])]}
        def get_klines(self, symbol, interval, limit, start_time=None):
            calls.append((symbol, interval))
            return bars_by_iv.get(interval, [])
    monkeypatch.setattr(C, "BinanceClient", BC)
    return r, recorded


def test_run_1h_records_shadow1h_and_never_touches_live(monkeypatch):
    import app.services.pump_flip_live as PL
    monkeypatch.setattr(PL, "open_live", lambda *a, **k: (_ for _ in ()).throw(AssertionError("실주문 호출")))
    t0 = 1_760_000_000_000 // H1 * H1
    bars = _retime(pump_series(), H1, t0)
    now = bars[-1]["t"] + H1 + 6 * 60_000
    calls = []
    r, rec = _env(monkeypatch, now, {"1h": _rows(bars, H1)}, calls, mode="on")   # "on" 이어도 그림자
    stat = T.run_family("1h")
    assert stat["active"] == 1 and ("ticker",) in calls and ("XUSDT", "1h") in calls
    assert rec and all(m == "shadow1h" for _, _, m in rec)
    assert json.loads(r.get("pumpflip1h:state:XUSDT"))["mode"] == "WATCH"
    assert r.get("pumpflip1h:arm:XUSDT") and r.get("pumpflip:arm:XUSDT") is None   # 4H 가족 키와 섞이지 않음
    assert json.loads(r.get("pumpflip1h:last"))["fam"] == "1h"


def test_worker_source_has_no_order_path():
    src = open("app/workers/pump_flip_tf_worker.py", encoding="utf-8").read()
    for bad in ("start_or_stop", "create_strategy_instance", "execution_service", "api_key=key"):   # Fix 526: 4hx 만 open_live 한 곳
        assert bad not in src
    assert src.count("PL.open_live(") == 1 and 'if fam.live and mode == "on"' in src
    assert T.FAMS["1h"].live is None and T.FAMS["1d"].live is None and T.FAMS["4hx"].live == "pumpflip4hx"


def test_ip_ban_and_off_make_zero_requests(monkeypatch):
    calls = []
    _env(monkeypatch, 1_760_000_000_000, {}, calls, ban=60)
    assert T.run_family("1h")["skipped"] == "ip_ban" and calls == []
    calls.clear()
    _env(monkeypatch, 1_760_000_000_000, {}, calls, mode="off")
    assert T.run_family("1d")["skipped"] == "off" and calls == []


def test_1d_quiet_hour_skips_idle_but_keeps_positions(monkeypatch):
    day = 1_760_000_000_000 // D1 * D1
    now = day + 21 * 60_000                                                   # UTC 00:21
    calls = []
    r, _ = _env(monkeypatch, now, {"1d": [], "15m": []}, calls, universe=["AUSDT", "BUSDT"])
    pos = {"mode": "SHORT", "entry": 1.0, "entry_t": day - D1, "sl": 1.2, "tp": 0.875, "lastb": day - 2 * D1, "last15": now - 2 * M15}
    r.setex("pumpflip1d:state:BUSDT", 3600, json.dumps(pos))
    stat = T.run_family("1d")
    assert stat["skipped"] == "quiet_idle" and stat["active"] == 1
    assert ("AUSDT", "1d") not in calls and ("BUSDT", "15m") in calls
    calls.clear()
    monkeypatch.setattr(W, "_now_ms", lambda: day + H1 + 6 * 60_000)        # UTC 01:06 → IDLE 도 본다(전 종목 캐시 재사용)
    T.run_family("1d")
    assert ("AUSDT", "1d") in calls and ("info",) not in calls


def test_1d_idle_cap_oldest_first(monkeypatch):
    day = 1_760_000_000_000 // D1 * D1
    syms = [f"S{i:03d}USDT" for i in range(5)]
    calls = []
    r, _ = _env(monkeypatch, day + 2 * H1, {"1d": []}, calls, universe=syms)
    monkeypatch.setattr(T, "FAMS", {**T.FAMS, "1d": T.Fam("1d", "1d", D1, "pumpflip1d", "shadow1d", (), "all", 2, (0, 1))})
    r.setex("pumpflip1d:state:S004USDT", 3600, json.dumps({"mode": "IDLE", "lastb": day - 3 * D1}))
    r.setex("pumpflip1d:state:S000USDT", 3600, json.dumps({"mode": "IDLE", "lastb": day - D1}))        # 이미 처리됨
    T.run_family("1d")
    assert [c[0] for c in calls if c[-1] == "1d"] == ["S001USDT", "S002USDT"]   # 처음 본 종목(lastb 0)부터 · 처리된 S000 제외


def test_scheduler_job_and_migration():
    src = open("app/workers/scheduler_runner.py", encoding="utf-8").read()
    assert 'guarded_job("pump_flip_tf"' in src and 'minute="6,21,36,51"' in src
    mig = open("alembic/versions/0044_pump_flip_tf.py", encoding="utf-8").read()
    assert "'mode', 'symbol', 'side', 'entry_ts'" in mig and "down_revision = '0043_pump_flip_trades'" in mig
    from app.models.pump_flip_trade import PumpFlipTrade
    cols = [tuple(c.name for c in uc.columns) for uc in PumpFlipTrade.__table__.constraints if uc.__class__.__name__ == "UniqueConstraint"]
    assert ("mode", "symbol", "side", "entry_ts") in cols
    assert all(len(f.db_mode) <= 8 for f in T.FAMS.values())


def test_record_close_only_matches_own_mode():
    """4H 와 1시간봉이 같은 종목·방향·진입 시각이면 close 는 자기 mode 행만 닫는다(예외 없음)."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from sqlalchemy import BigInteger
    from sqlalchemy.ext.compiler import compiles
    from app.models.pump_flip_trade import PumpFlipTrade

    @compiles(BigInteger, "sqlite")
    def _bi(t, c, **kw):   # noqa: ANN001 — sqlite 는 INTEGER PRIMARY KEY 만 자동 번호
        return "INTEGER"
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    PumpFlipTrade.__table__.create(eng)
    t = 1_760_000_000_000
    op = {"type": "open", "side": "SHORT", "price": 1.0, "t": t, "sl": 1.2, "tp": 0.875, "sig_t": t - H1, "hi7": 1.1, "prior": False}
    with Session(eng) as db:
        assert W._record(db, "XUSDT", op, "shadow") and W._record(db, "XUSDT", op, "shadow1h")
        assert W._record(db, "XUSDT", op, "shadow1h") is None                 # 같은 가족 중복은 무시
        db.commit()
        cl = {"type": "close", "side": "SHORT", "price": 0.875, "t": t + H1, "why": "익절", "roi": 24.8, "entry_t": t}
        assert W._record(db, "XUSDT", cl, "shadow1h")
        db.commit()
        rows = {r.mode: r.status for r in db.query(PumpFlipTrade).all()}
        assert rows == {"shadow": "OPEN", "shadow1h": "CLOSED"}
