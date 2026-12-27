"""Fix 596 일봉 돌파·추적손절 그림자 — 규칙 경계 · 워커(가짜 거래소) · 주문 없음."""
import json
from pathlib import Path

import pytest

from app.services import breakout_trail as B

T0 = 1_700_006_400_000 // B.D1 * B.D1
APP = Path(__file__).resolve().parents[1] / "app"


def flat(n=140, p=100.0, qv=5e7, w=1.0):
    return [{"t": T0 + k * B.D1, "o": p, "h": p + w, "l": p - w, "c": p, "qv": qv} for k in range(n)]


def add(bars, o, h, l, c, qv=5e7):
    return bars + [{"t": bars[-1]["t"] + B.D1, "o": o, "h": h, "l": l, "c": c, "qv": qv}]


def test_breakout_both_sides_and_equal_is_not_a_signal():
    up, dn, eq = add(flat(), 100, 111, 99, 110), add(flat(), 100, 101, 89, 90), add(flat(), 100, 111, 99, 100)
    day = up[-1]["t"]
    got = B.signals({"AUSDT": up, "BUSDT": dn, "CUSDT": eq}, day, set(), {})
    assert [(x["symbol"], x["n"], x["side"]) for x in got] == [("AUSDT", 20, "LONG"), ("AUSDT", 55, "LONG"), ("BUSDT", 20, "SHORT"), ("BUSDT", 55, "SHORT")]
    assert got[0]["dist"] == pytest.approx(3 * (19 * 2 + 12) / 20 / 110)          # TR: 평소 2 · 마지막 111−99


def test_universe_rules():
    base = add(flat(), 100, 111, 99, 110)
    day = base[-1]["t"]
    assert B.rank({"AUSDT": base}, day) == ["AUSDT"]
    assert B.rank({"AUSDT": base[-129:]}, day) == []                              # 130일 미만
    assert B.rank({"AUSDT": base[:50] + base[51:]}, day) == []                    # 봉 빠짐
    assert B.rank({"AUSDT": [dict(b, qv=9.9e6) for b in base]}, day) == []
    assert B.rank({"USDCUSDT": base}, day) == [] and B.rank({"AUSDT": base}, day + B.D1) == []
    many = {f"S{k:02d}USDT": [dict(b, qv=2e7 + k) for b in base] for k in range(35)}
    assert B.rank(many, day) == [f"S{k:02d}USDT" for k in range(34, 4, -1)]
    bad = [dict(b) for b in base]
    bad[-3]["c"] = float("nan")
    assert B.signals({"AUSDT": bad}, day, set(), {}) == []


def test_replay_gap_entry_day_and_trailing():
    b = flat(60)
    t = b[-1]["t"] + B.D1
    r = B.replay("LONG", 100, 90, t, add(b, 100, 101, 89, 95), t)                 # 진입한 날 손절
    assert r["closed"] and r["price"] == 90
    two = add(add(b, 100, 101, 95, 100), 80, 85, 79, 84)                          # 다음 날 갭 하락 = 시가
    assert B.replay("LONG", 100, 90, t, two, t + B.D1)["price"] == 80
    up = add(b, 100, 131, 99, 130)
    r = B.replay("LONG", 100, 90, t, up, t)
    assert not r["closed"] and r["stop"] == pytest.approx(130 - 3 * (19 * 2 + 32) / 20) and r["best"] == 130
    r = B.replay("SHORT", 100, 110, t, add(b, 100, 101, 69, 70), t)
    assert r["stop"] == pytest.approx(70 + 3 * (19 * 2 + 32) / 20)
    assert B.replay("LONG", 100, 90, t, b, t)["gap"]                              # 진입일 봉이 없음


def test_net_and_r():
    assert B.net_pct("LONG", 100, 110) == pytest.approx(10 - 0.1 - 0.22)
    assert B.net_pct("SHORT", 100, 110) == pytest.approx(-10 - 0.1 - 0.22)
    assert B.r_of(-10.28, 100, 90) == pytest.approx(-1.028)


# ---- 워커 ----
@pytest.fixture()
def env(monkeypatch):
    from sqlalchemy import BigInteger, create_engine
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import Session
    import app.integrations.binance.client as C
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    from app.workers import breakout_trail_worker as BW
    from app.workers import pump_flip_worker as W

    @compiles(BigInteger, "sqlite")
    def _bi(t, c, **kw):   # noqa: ANN001
        return "INTEGER"
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Row.__table__.create(eng)
    st = {"mode": "shadow", "bars": {}, "now": 0, "fail": set(), "ban": 0, "calls": 0, "dead": set(), "long": set()}

    class R:
        d: dict = {}

        def get(self, k):
            return self.d.get(k)

        def set(self, k, v):
            self.d[k] = v

        def setex(self, k, ttl, v):
            self.d[k] = v
    red = R()
    red.d = {}

    class BC:
        def __init__(self, **kw):
            assert kw["api_key"] == "" and kw["api_secret"] == ""

        def get_exchange_info(self):
            return {"symbols": [{"symbol": s, "quoteAsset": "USDT", "contractType": "PERPETUAL", "status": "SETTLING" if s in st["dead"] else "TRADING",
                                 "underlyingType": "COIN"} for s in st["bars"]]}

        def get_24hr_ticker(self):
            return [{"symbol": s, "quoteVolume": "1"} for s in st["bars"]]

        def get_klines(self, symbol, interval, limit):
            st["calls"] += 1
            assert interval == "1d" and limit == (1500 if symbol in st["long"] else 499)
            if symbol in st["fail"]:
                raise RuntimeError("x")
            return [[b["t"], b["o"], b["h"], b["l"], b["c"], 0, 0, b["qv"]] for b in st["bars"][symbol] if b["t"] <= st["now"]][-limit:]
    monkeypatch.setattr(BW, "SessionLocal", lambda: Session(eng))
    monkeypatch.setattr(BW, "get_redis_client", lambda: red)
    monkeypatch.setattr(W, "_setting", lambda db, k, d: st["mode"] if k == "breakout_trail_mode" else "0" if k == "breakout_trail_telegram" else d)
    monkeypatch.setattr(W, "_now_ms", lambda: st["now"])
    monkeypatch.setattr(C, "get_ip_ban_remaining_sec", lambda: st["ban"])
    monkeypatch.setattr(C, "BinanceClient", BC)
    for k in range(40):
        st["bars"][f"F{k:02d}USDT"] = flat(150)                                   # 움직임 없는 종목(순위 채우기)
    a = add(flat(), 100, 111, 99, 110, 9e7)                                       # 140번째 날 돌파
    a = add(a, 112, 121, 108, 120, 9e7)                                           # 진입일 시가 112
    a = add(a, 120, 122, 60, 70, 9e7)                                             # 손절
    for _ in range(7):
        a = add(a, 70, 71, 69, 70, 9e7)
    st["bars"]["AUSDT"] = a
    st["at"] = lambda i, h=2: a[i]["t"] + B.D1 + h * 3_600_000                    # i 봉 마감 뒤 h 시간

    def rows():
        with Session(eng) as db:
            return db.query(Row).order_by(Row.id).all()
    return st, red, BW, rows


def test_worker_open_trail_close(env):
    st, red, BW, rows = env
    st["now"] = st["at"](140)
    s = BW.run_breakout_trail_once()
    assert s["opened"] == 2 and s["skipped"] is None
    assert [(r.mode, r.side, float(r.entry_price)) for r in rows()] == [("brk20", "LONG", 112.0), ("brk55", "LONG", 112.0)]
    n = st["calls"]
    assert BW.run_breakout_trail_once()["skipped"] == "done" and st["calls"] == n   # 하루 한 번
    red.d.clear()
    BW.run_breakout_trail_once()                                                   # 기억이 지워져도 행은 그대로
    assert len(rows()) == 2
    st["now"] = st["at"](141)
    first = float(rows()[0].sl_price)
    assert BW.run_breakout_trail_once()["held"] == 2 and float(rows()[0].sl_price) > first == float(rows()[0].hi7)
    st["now"] = st["at"](142)
    s = BW.run_breakout_trail_once()
    assert s["closed"] == 2
    r = rows()[0]
    assert r.status == "CLOSED" and r.exit_reason == "추적손절" and float(r.exit_price) == pytest.approx(float(r.sl_price))
    assert float(r.roi_pct) == pytest.approx(B.net_pct("LONG", 112.0, float(r.exit_price)), abs=1e-3)


def test_worker_catches_up_same_as_daily(env):
    st, red, BW, rows = env
    red.d["brk:day"] = str(st["bars"]["AUSDT"][139]["t"])
    st["now"] = st["at"](143)
    s = BW.run_breakout_trail_once()
    assert s["days"] == 4 and s["opened"] >= 2 and s["closed"] >= 2
    assert [float(r.entry_price) for r in rows()][:2] == [112.0, 112.0]


def test_worker_skips(env):
    st, red, BW, rows = env
    st["now"] = st["at"](140, 0)
    assert BW.run_breakout_trail_once()["skipped"] == "quiet" and st["calls"] == 0
    st["now"] = st["at"](140)
    st["mode"] = "off"
    assert BW.run_breakout_trail_once()["skipped"] == "off"
    st["mode"], st["ban"] = "shadow", 60
    assert BW.run_breakout_trail_once()["skipped"] == "ip_ban" and st["calls"] == 0
    st["ban"], st["fail"] = 0, {f"F{k:02d}USDT" for k in range(5)}
    assert BW.run_breakout_trail_once()["skipped"] == "too_many_missing"
    assert not rows() and "brk:day" not in red.d                                   # 판정을 미뤘으니 다음 회차에 다시
    st["fail"] = {"F00USDT"}
    assert BW.run_breakout_trail_once()["skipped"] == "wait_missing"                # 하나라도 못 받으면 미룬다
    st["now"] = st["at"](140, 6)
    assert BW.run_breakout_trail_once()["opened"] == 2                              # 6시까지 안 되면 빼고 처리
    assert json.loads(red.d["brk:last"])["missing"] == ["F00USDT"]


def test_worker_breakout_day_fetch_failure_is_not_lost(env):
    st, red, BW, rows = env
    st["now"], st["fail"] = st["at"](140), {"AUSDT"}
    assert BW.run_breakout_trail_once()["skipped"] == "wait_missing" and not rows()
    st["fail"], st["now"] = set(), st["at"](140, 3)
    assert BW.run_breakout_trail_once()["opened"] == 2


@pytest.mark.parametrize("how", ["error", "empty", "old_bars_only"])
def test_worker_delisted_without_bars_frees_the_slot(env, how):
    st, red, BW, rows = env
    st["now"] = st["at"](140)
    BW.run_breakout_trail_once()
    stop = float(rows()[0].sl_price)
    st["dead"] = {"AUSDT"}
    if how == "error":
        st["fail"] = {"AUSDT"}
    elif how == "old_bars_only":                                                   # 진입한 날 폐지 — 진입 전 봉만 남는다 (Gemini 심판)
        st["bars"]["AUSDT"] = st["bars"]["AUSDT"][:141]
    else:
        st["bars"]["AUSDT"] = []
    st["now"] = st["at"](141)
    s = BW.run_breakout_trail_once()
    if how == "error":                                                             # 조회 오류는 일시적일 수 있다 → 6시까지 다시 받아 본다
        assert s["skipped"] == "wait_missing" and {r.status for r in rows()} == {"OPEN"}
        st["now"] = st["at"](141, 6)
        s = BW.run_breakout_trail_once()
    assert s["skipped"] is None and s["closed"] == 2 and s["failed"] == 0            # 끝난 종목은 실패로 세지 않는다
    assert {(r.exit_reason, float(r.exit_price)) for r in rows()} == {("폐지추정", stop)}


def test_worker_entry_day_bar_missing_forever(env):
    st, red, BW, rows = env
    st["now"] = st["at"](140)
    BW.run_breakout_trail_once()
    a = st["bars"]["AUSDT"]
    st["bars"]["AUSDT"] = [b for b in a if b["t"] != a[141]["t"]]
    st["now"] = st["at"](144)
    assert BW.run_breakout_trail_once()["closed"] >= 2
    assert {r.exit_reason for r in rows()[:2]} == {"봉빠짐"}


def test_worker_very_long_hold_still_stops(env):
    """499봉 창보다 오래 들어도 손절한다 (Gemini 심판)."""
    st, red, BW, rows = env
    st["now"] = st["at"](140)
    BW.run_breakout_trail_once()
    a = st["bars"]["AUSDT"][:142]
    for _ in range(600):
        p = a[-1]["c"] * 1.001
        a = add(a, a[-1]["c"], p * 1.002, a[-1]["c"] * 0.999, p, 9e7)
    a = add(a, a[-1]["c"], a[-1]["c"], 1, 2, 9e7)                                   # 폭락
    st["bars"] = {k: (a if k == "AUSDT" else flat(len(a))) for k in st["bars"]}
    st["long"] = {"AUSDT"}
    red.d["brk:day"] = str(a[-3]["t"])
    st["now"] = a[-1]["t"] + B.D1 + 2 * 3_600_000
    assert BW.run_breakout_trail_once()["closed"] == 2
    r = rows()[0]
    assert r.exit_reason == "추적손절" and float(r.exit_price) == float(r.sl_price) > 150


def test_worker_long_stop_is_reported(env):
    st, red, BW, rows = env
    red.d["brk:day"] = str(st["bars"]["AUSDT"][130]["t"])
    st["now"] = st["at"](143)
    s = BW.run_breakout_trail_once()
    assert s["days"] == 5 and s["lost_days"] == 8


def test_sma_filter_is_required():
    def tail(p0, c):
        b = flat(80, p0) + [{"t": T0 + (80 + k) * B.D1, "o": 100, "h": 101, "l": 99, "c": 100, "qv": 5e7} for k in range(60)]
        return add(b, 100, max(c, 100) + 1, min(c, 100) - 1, c)
    up, dn = tail(300, 105), tail(30, 95)                                           # 60일 신고가지만 100일선 아래 · 신저가지만 위
    assert B.signals({"AUSDT": up, "BUSDT": dn}, up[-1]["t"], set(), {}) == []


def test_exact_age_and_twenty_day_only():
    b = add(flat(129), 100, 111, 99, 110)                                           # 정확히 130봉
    assert B.rank({"AUSDT": b}, b[-1]["t"]) == ["AUSDT"] and B.rank({"AUSDT": b[1:]}, b[-1]["t"]) == []
    x = flat(110) + [{"t": T0 + (110 + k) * B.D1, "o": 100, "h": 121, "l": 99, "c": 120 if k < 5 else 100, "qv": 5e7} for k in range(30)]
    x = add(x, 100, 111, 99, 110)                                                   # 26~30일 전 종가 120 → 20일만 신고가
    assert [(s["n"], s["side"]) for s in B.signals({"AUSDT": x}, x[-1]["t"], set(), {})] == [(20, "LONG")]
    assert len(B.signals({f"S{k:02d}USDT": b for k in range(30)}, b[-1]["t"], set(), {"LONG": 5})) == B.SIDE_MAX - 5


def test_short_side_cap_and_close_on_the_average():
    b = add(flat(), 100, 101, 89, 90)
    got = B.signals({f"S{k:02d}USDT": b for k in range(30)}, b[-1]["t"], set(), {"SHORT": 5, "LONG": 16})
    assert len(got) == B.SIDE_MAX - 5 and {s["side"] for s in got} == {"SHORT"}
    x = [{"t": T0 + k * B.D1, "o": c, "h": c + 1, "l": c - 1, "c": c, "qv": 5e7} for k, c in enumerate([100] * 60 + [191] * 20 + [96] * 59)]
    assert (sum(y["c"] for y in x[-99:]) + 116) / 100 == 116                        # 종가 116 = 100일 평균 116 (정수로 딱 맞춤)
    for c, n in ((116, 0), (117, 2)):                                               # 55일 신고가라도 평균과 같으면 신호 없음
        z = add(x, 96, 120, 95, c)
        assert len(B.signals({"AUSDT": z}, z[-1]["t"], set(), {})) == n


def test_window_never_crashes_or_accepts_duplicates():
    b = flat(130)
    assert B.atr20(b, 500) is None and B.atr20(b, 129) is not None
    dup = [dict(x) for x in b]
    dup[120]["t"] = dup[119]["t"]
    assert B.atr20(dup, 129) is None
    b[125]["h"] = 1
    assert B.atr20(b, 129) is None


def test_stop_distance_limits_are_exclusive(monkeypatch):
    b = add(flat(), 100, 101, 99, 100.5)
    for atr, n in ((0.01 * 100.5 / 3 * 0.999, 0), (0.01 * 100.5 / 3 * 1.001, 2), (0.9 * 100.5 / 3 * 0.999, 2), (0.9 * 100.5 / 3 * 1.001, 0)):
        monkeypatch.setattr(B, "atr20", lambda bars, i, a=atr: a)
        assert len(B.signals({"AUSDT": b}, b[-1]["t"], set(), {})) == n, atr


def test_same_trades_as_the_study():
    np = pytest.importorskip("numpy")
    import sys
    sys.path.insert(0, str(APP.parent / "scripts" / "entry_condition_study"))
    try:
        X = pytest.importorskip("breakout_trail_study_2026_12_27")
    finally:
        sys.path.pop(0)
    from sqlalchemy import BigInteger, create_engine
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import Session
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    from app.workers import breakout_trail_worker as BW

    @compiles(BigInteger, "sqlite")
    def _bi(t, c, **kw):   # noqa: ANN001
        return "INTEGER"
    rng = np.random.default_rng(596)
    n, m, a = 330, 36, 150
    ret = rng.normal(0, .035, (n, m)) + .02 * np.sin(np.arange(n)[:, None] / 25 + rng.random(m) * 6)
    C = 100 * np.exp(np.cumsum(ret, axis=0))
    O = np.vstack([np.full((1, m), 100.), C[:-1]]) * np.exp(rng.normal(0, .004, (n, m)))
    H = np.maximum(O, C) * (1 + rng.random((n, m)) * .02)
    L = np.minimum(O, C) * (1 - rng.random((n, m)) * .02)
    Q = np.exp(rng.normal(17, .3, (n, m)) + rng.normal(0, .8, m))
    tr = X.simulate(O, H, L, C, Q, np.zeros((n, m)), a)[3]
    want = sorted((f"S{j:02d}USDT", i, e, s) for i, e, j, s, _ in tr if e < n - 1)
    eng = create_engine("sqlite://")
    Row.__table__.create(eng)
    bars = {f"S{j:02d}USDT": [{"t": T0 + i * B.D1, "o": O[i, j], "h": H[i, j], "l": L[i, j], "c": C[i, j], "qv": Q[i, j]} for i in range(n)] for j in range(m)}
    from datetime import timezone
    with Session(eng) as db:
        for i in range(a - 5, n - 1):
            BW.process_day(db, T0 + i * B.D1, {s: b[:i + 1] for s, b in bars.items()}, {s: b[i + 1]["o"] for s, b in bars.items()}, set(bars))
        got = sorted((r.symbol, (r.entry_ts - T0) // B.D1, (int(r.closed_at.replace(tzinfo=timezone.utc).timestamp() * 1000) - T0) // B.D1 - 1,
                      1 if r.side == "LONG" else -1) for r in db.query(Row).filter(Row.status == "CLOSED"))
    assert len(want) > 60 and {x[3] for x in want} == {1, -1}
    assert got == [x for x in want if x[2] < n - 1]


def test_worker_delisted_closes_at_last_price(env):
    st, red, BW, rows = env
    st["now"] = st["at"](140)
    BW.run_breakout_trail_once()
    st["bars"]["AUSDT"] = st["bars"]["AUSDT"][:142]                                # 진입일까지만 있고 끊김
    st["now"] += 2 * B.D1
    assert BW.run_breakout_trail_once()["closed"] == 0 and {r.status for r in rows()} == {"OPEN"}   # 거래 중인데 봉만 없음 = 보류
    red.d.pop("brk:day")
    st["dead"] = {"AUSDT"}
    assert BW.run_breakout_trail_once()["closed"] == 2
    assert {(r.exit_reason, float(r.exit_price)) for r in rows()} == {("거래종료", 120.0)}


def test_worker_permanent_hole_closes_instead_of_stuck(env):
    st, red, BW, rows = env
    st["now"] = st["at"](140)
    BW.run_breakout_trail_once()
    a = st["bars"]["AUSDT"]
    st["now"] = st["at"](143)
    st["bars"]["AUSDT"] = [b for b in a if b["t"] != a[142]["t"]]                  # 손절 난 날의 봉이 영영 없음
    assert BW.run_breakout_trail_once()["closed"] == 2
    assert {(r.exit_reason, float(r.exit_price)) for r in rows()} == {("봉빠짐", 120.0)}


def test_no_order_code_and_wiring():
    for f in ("workers/breakout_trail_worker.py", "services/breakout_trail.py"):
        src = (APP / f).read_text(encoding="utf-8")
        for bad in ("execution_service", "strategy_service", "new_order", "place_", "StrategyInstance", "decrypt"):
            assert bad not in src, (f, bad)
    b = (APP / "workers/scheduler_runner.py").read_bytes()
    assert b'id="breakout_trail"' in b and b.count(b"\n") == b.count(b"\r\n")
    from app.api.v1 import strategy_activity as SA
    assert all(m in SA.SHADOW_MODES and m in SA.NOTE_KEYS and len(m) <= 8 for m in B.MODES)
    assert "r.tp == null ? '없음'" in (APP / "static/js/strategy-activity.js").read_text(encoding="utf-8")
