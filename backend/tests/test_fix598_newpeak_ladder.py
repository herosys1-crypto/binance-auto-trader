"""Fix 598 새 최고점 사다리 SHORT 그림자 — 규칙 경계 · 워커(가짜 거래소) · 주문 없음."""
import json
from pathlib import Path

import pytest

from app.services import newpeak_ladder as L

T0 = 1_700_006_400_000 // L.H4 * L.H4
APP = Path(__file__).resolve().parents[1] / "app"


def h4bars(rows, t=T0):
    """(o,h,l,c) 4시간봉 → 1시간봉 넷 (고저는 둘째 시간에)."""
    out = []
    for k, (o, h, low, c) in enumerate(rows):
        for i in range(4):
            a, b = (o, o) if i < 3 else (o, c)
            hi, lo = (max(h, o), min(low, o)) if i == 1 else (max(a, b), min(a, b))
            out.append({"t": t + k * L.H4 + i * L.H1, "o": a, "h": hi, "l": lo, "c": b, "qv": 1e7})
    return out


def surge4(top=125.0, qv=5e6):
    """평평한 41봉 → 급등봉 → 꺾인 봉 (43개)."""
    b = [{"t": T0 + k * L.H4, "o": 100, "h": 100, "l": 100, "c": 100, "qv": qv} for k in range(41)]
    b.append({"t": T0 + 41 * L.H4, "o": 100, "h": top, "l": 100, "c": min(top, 120) - 1, "qv": qv})
    return b + [{"t": T0 + 42 * L.H4, "o": min(top, 120) - 1, "h": min(top, 120) - 1, "l": 110, "c": 112, "qv": qv}]


def test_first_signal_boundaries():
    b = surge4()
    t = b[-1]["t"]
    assert L.first_signal(b, t) == {"ref": 125.0, "surge": pytest.approx(0.25), "entry_t": t + L.H4}
    assert L.first_signal(surge4(120.1), t)["surge"] == pytest.approx(0.201)
    assert L.first_signal(surge4(119.9), t) is None
    assert L.first_signal(surge4(qv=1.6e6), t) is None                            # 하루 거래대금 960만
    assert L.first_signal(b[1:], t) is None and L.first_signal(b[:20] + b[21:], t) is None
    up = [dict(x) for x in b]
    up[-1]["c"] = 121
    assert L.first_signal(up, t) is None                                          # 양봉
    old = [dict(x) for x in b]
    old[5]["h"] = 130
    assert L.first_signal(old, t) is None                                         # 7일 최고가 아님
    bad = [dict(x) for x in b]
    bad[10]["c"] = float("nan")
    assert L.first_signal(bad, t) is None


def run(rows, ref=125.0, **kw):
    pre = h4bars([(120, 121, 110, 112)], T0 - L.H4)
    return L.replay(T0, ref, pre + h4bars(rows), **kw)


def test_stop_then_waits_for_new_peak():
    r = run([(100, 126, 100, 120)])                                               # 손절 125 · 고가 126
    g = r["legs"][0]
    assert (g["entry"], g["exit"], g["why"], r["over"]) == (100, 125.0, "손절", False) and r["stop"] is None
    # 꺾였지만 새 최고점(>125)이 아니다 → 2단계 없음
    assert len(run([(100, 125, 100, 120), (120, 121, 105, 110), (110, 111, 100, 105)])["legs"]) == 1
    # 새 최고점 뒤 꺾임 → 300 진입
    r = run([(100, 126, 100, 126), (126, 140, 125, 130), (130, 131, 120, 122), (121, 122, 119, 120)])
    assert [x["stage"] for x in r["legs"]] == [1, 2] and r["legs"][1]["entry"] == 121
    assert r["tp"] == pytest.approx(121 * (1 - max(.2, (25 + .1 + .125 + .3) / 300 + .1)))     # 잃은 돈까지


def test_open_position_is_averaged_and_closes_together():
    r = run([(120, 126, 119, 126), (126, 135, 125, 130), (130, 131, 124, 125), (125, 126, 124, 125)])
    assert [x["stage"] for x in r["legs"]] == [1, 2] and not any(x["closed"] for x in r["legs"])
    av = 400 / (100 / 120 + 300 / 125)
    assert r["stop"] == pytest.approx(av * 1.25)
    r = run([(120, 126, 119, 126), (126, 135, 125, 130), (130, 131, 124, 125), (125, 126, 60, 70)])
    assert r["over"] and [x["exit"] for x in r["legs"]] == [pytest.approx(av * .8)] * 2 and {x["why"] for x in r["legs"]} == {"익절"}


def test_next_stage_needs_price_at_or_above_last_entry():
    # 새 최고점 뒤 꺾인 봉의 종가가 앞 진입가보다 낮으면 안 들어간다
    assert len(run([(120, 126, 119, 126), (126, 135, 118, 119.9), (119, 119, 118, 118.5), (118, 118, 117, 117)])["legs"]) == 1


def test_fourth_is_last_and_wait_end_and_dead_symbol():
    up, p = [], 100.0
    for _ in range(12):
        up += [(p, p * 1.4, p, p * 1.35), (p * 1.35, p * 1.36, p * 1.2, p * 1.25)]
        p *= 1.25
    r = run(up)
    assert len(r["legs"]) == 4 and r["over"] and r["over_why"] == "손절"
    assert -4000 < r["real"] < -700
    flat = [(100, 126, 100, 120)] + [(120, 120, 120, 120)] * 200
    r = run(flat)
    assert r["over"] and r["over_why"] == L.WAIT_TAIL and r["over_t"] - T0 <= 724 * L.H1
    r = run([(100, 101, 99, 100)], upto=T0 + 80 * L.H1)
    assert r["over_why"] == "거래종료" and r["legs"][0]["exit"] == 100
    assert not run([(100, 101, 99, 100)], upto=T0 + 40 * L.H1)["over"]


def test_partial_bar_only_enters():
    r = L.replay(T0, 125.0, [{"t": T0, "o": 100.0}])
    assert r["legs"][0]["entry"] == 100 and not r["over"] and r["stop"] == 125 and r["tp"] == pytest.approx(80)
    assert L.replay(T0, 125.0, [])["legs"] == []


def test_is_over():
    assert not L.is_over([(1, "OPEN", None)]) and not L.is_over([(1, "CLOSED", "손절")]) and not L.is_over([(2, "CLOSED", "기한손절"), (1, "CLOSED", "손절")])
    assert L.is_over([(1, "CLOSED", "손절"), (2, "CLOSED", "익절")]) and L.is_over([(4, "CLOSED", "손절")]) and L.is_over([(1, "CLOSED", "손절·대기끝")])


# ---- 워커 ----
@pytest.fixture()
def env(monkeypatch):
    from sqlalchemy import BigInteger, create_engine
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import Session
    import app.integrations.binance.client as C
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    from app.workers import newpeak_ladder_worker as NW
    from app.workers import pump_flip_worker as W

    @compiles(BigInteger, "sqlite")
    def _bi(t, c, **kw):   # noqa: ANN001
        return "INTEGER"
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Row.__table__.create(eng)
    st = {"mode": "shadow", "bars": {}, "now": 0, "fail": set(), "ban": 0, "calls": 0}

    class R:
        d: dict = {}

        def get(self, k):
            return self.d.get(k)

        def setex(self, k, ttl, v):
            self.d[k] = v
    red = R()
    red.d = {}

    class BC:
        def __init__(self, **kw):
            assert kw["api_key"] == "" and kw["api_secret"] == ""

        def get_exchange_info(self):
            return {"symbols": [{"symbol": s, "quoteAsset": "USDT", "contractType": "PERPETUAL", "status": "TRADING", "underlyingType": "COIN"} for s in st["bars"]]}

        def get_24hr_ticker(self):
            return [{"symbol": s, "quoteVolume": "3e7"} for s in st["bars"]]

        def get_klines(self, symbol, interval, limit, start_time=None):
            st["calls"] += 1
            if symbol in st["fail"]:
                raise RuntimeError("x")
            iv, b = (L.H1, st["bars"][symbol]) if interval == "1h" else (L.H4, four(st["bars"][symbol]))
            b = [x for x in b if x["t"] <= st["now"]]
            b = [x for x in b if x["t"] >= start_time][:limit] if start_time is not None else b[-limit:]
            return [[x["t"], x["o"], x["h"], x["l"], x["c"], 0, 0, x["qv"]] for x in b]

    def four(b):
        g = {}
        for x in b:
            g.setdefault(x["t"] // L.H4 * L.H4, []).append(x)
        return [{"t": t, "o": v[0]["o"], "h": max(x["h"] for x in v), "l": min(x["l"] for x in v), "c": v[-1]["c"], "qv": sum(x["qv"] for x in v)} for t, v in sorted(g.items())]
    monkeypatch.setattr(NW, "SessionLocal", lambda: Session(eng))
    monkeypatch.setattr(NW, "get_redis_client", lambda: red)
    monkeypatch.setattr(W, "_setting", lambda db, k, d: st["mode"] if k == "newpeak_ladder_mode" else "0" if k == "newpeak_ladder_telegram" else d)
    monkeypatch.setattr(W, "_now_ms", lambda: st["now"])
    monkeypatch.setattr(C, "get_ip_ban_remaining_sec", lambda: st["ban"])
    monkeypatch.setattr(C, "BinanceClient", BC)
    path = [(100, 100, 100, 100)] * 41 + [(100, 125, 100, 120), (120, 121, 110, 112),        # 신호 = 42번째 봉
                                          (112, 141, 112, 139), (139, 150, 138, 145), (145, 146, 130, 135),      # 손절 140 → 새 최고점 → 꺾임
                                          (135, 136, 90, 92)] + [(92, 92, 92, 92)] * 6
    st["bars"]["AUSDT"] = h4bars(path)
    for k in range(25):
        st["bars"][f"F{k:02d}USDT"] = h4bars([(100, 100, 100, 100)] * len(path))
    st["at"] = lambda k, m=8: T0 + (k + 1) * L.H4 + m * 60_000                    # k 번째 4시간봉 마감 뒤 m 분

    def rows():
        with Session(eng) as db:
            return db.query(Row).order_by(Row.id).all()
    return st, red, NW, rows


def test_worker_walks_a_cycle(env):
    st, red, NW, rows = env
    st["now"] = st["at"](42)
    s = NW.run_newpeak_ladder_once()
    assert (s["opened"], s["active"], s["skipped"]) == (1, 1, None)
    a = rows()[0]
    assert (a.mode, a.side, float(a.entry_price), float(a.sl_price), float(a.hi7), a.status) == ("npk1", "SHORT", 112, 140, 125, "OPEN")
    n = st["calls"]
    assert NW.run_newpeak_ladder_once()["skipped"] == "done" and st["calls"] == n
    for k in (43, 44, 45):
        st["now"] = st["at"](k)
        NW.run_newpeak_ladder_once()
    r = rows()
    assert [(x.mode, x.status, x.exit_reason) for x in r] == [("npk1", "CLOSED", "손절"), ("npk2", "OPEN", None)]
    assert float(r[1].entry_price) == 135 and float(r[0].roi_pct) == pytest.approx(L.leg_pct(112, 140), abs=1e-3)
    st["now"] = st["at"](46)
    s = NW.run_newpeak_ladder_once()
    assert s["closed"] == 1 and s["active"] == 0 and rows()[1].exit_reason == "익절"
    assert sum(L.STAGES[int(x.mode[3:]) - 1] * float(x.roi_pct) / 100 for x in rows()) > 0       # 회복


def test_worker_late_and_redis_loss_give_the_same_rows(env):
    st, red, NW, rows = env
    st["now"] = st["at"](42)
    NW.run_newpeak_ladder_once()
    red.d.clear()
    NW.run_newpeak_ladder_once()
    assert len(rows()) == 1                                                       # 기억이 지워져도 겹치지 않는다
    st["now"] = st["at"](50, 200)                                                 # 며칠 멈췄다 켜짐
    s = NW.run_newpeak_ladder_once()
    assert s["skipped"] == "scan_late" and [(x.mode, x.exit_reason) for x in rows()] == [("npk1", "손절"), ("npk2", "익절")]
    assert [int(x.entry_ts) for x in rows()] == [T0 + 43 * L.H4, T0 + 46 * L.H4]


def test_worker_batches_and_isolates_failures(env, monkeypatch):
    st, red, NW, rows = env
    for k in range(5):
        st["bars"][f"B{k}USDT"] = st["bars"]["AUSDT"]
    st["now"] = st["at"](42)
    assert NW.run_newpeak_ladder_once()["opened"] == 6
    monkeypatch.setattr(NW, "PER_RUN", 4)
    st["now"], st["fail"] = st["at"](43), {"AUSDT"}
    a, b = NW.run_newpeak_ladder_once(), NW.run_newpeak_ladder_once()
    assert (a["replayed"], a["left"], b["replayed"], b["left"]) == (3, 3, 2, 1)
    for _ in range(4):
        c = NW.run_newpeak_ladder_once()
    assert c["skipped"] == "done"                                                 # MAX_TRY 뒤 이번 봉은 포기
    st["now"], st["fail"] = st["at"](44), set()
    for _ in range(3):
        NW.run_newpeak_ladder_once()
    assert sum(x.symbol == "AUSDT" and x.exit_reason == "손절" for x in rows()) == 1


def test_worker_skips_and_retries_scan(env):
    st, red, NW, rows = env
    st["now"], st["mode"] = st["at"](42), "off"
    assert NW.run_newpeak_ladder_once()["skipped"] == "off"
    st["mode"], st["ban"] = "on", 60
    assert NW.run_newpeak_ladder_once()["skipped"] == "ip_ban" and st["calls"] == 0
    st["ban"], st["fail"] = 0, {"F01USDT", "F02USDT", "F03USDT"}
    assert NW.run_newpeak_ladder_once()["skipped"] == "too_many_missing" and rows() == []
    st["fail"] = set()
    assert NW.run_newpeak_ladder_once()["opened"] == 1                            # on 이어도 가상 행만


def test_no_order_code_and_wiring():
    src = (APP / "services/newpeak_ladder.py").read_text(encoding="utf-8") + (APP / "workers/newpeak_ladder_worker.py").read_text(encoding="utf-8")
    for w in ("place_order", "new_order", "execution_service", "create_strategy_instance", "StrategyInstance", "decrypt_text"):
        assert w not in src
    assert 'id="newpeak_ladder"' in (APP / "workers/scheduler_runner.py").read_text(encoding="utf-8")
    from app.api.v1.strategy_activity import NOTE_KEYS, SHADOW_MODES
    from app.integrations.binance.weight_priority import LOW_PRIORITY_CALLERS
    assert {"npk3", "npk4"} <= set(SHADOW_MODES) & set(NOTE_KEYS) and "newpeak_ladder" in LOW_PRIORITY_CALLERS
    assert json.dumps(L.replay(T0, 1.0, [{"t": T0, "o": 1.0}]))


def flat1(n, p, t):
    return [{"t": t + k * L.H1, "o": p, "h": p, "l": p, "c": p, "qv": 1e6} for k in range(n)]


def test_time_boundaries():
    for p, why in ((99.0, L.TIME_WIN), (101.0, L.TIME_LOSS)):
        b = flat1(1, 100.0, T0) + flat1(1440, p, T0 + L.H1)
        assert not L.replay(T0, 125.0, b[:1440])["legs"][0]["closed"]             # 1439시간째
        g = L.replay(T0, 125.0, b)["legs"][0]
        assert g["why"] == why and g["exit_t"] == T0 + 1440 * L.H1
    b = h4bars([(100, 126, 100, 120)]) + flat1(800, 120.0, T0 + L.H4)              # 새 최고점 봉 = T0 (126 > 125)
    r = L.replay(T0, 125.0, b)
    assert r["over_t"] == T0 + 723 * L.H1                                         # 720시간을 넘긴 첫 4시간봉 마감


def test_reversal_must_come_within_two_bars_of_the_peak():
    peak = [(100, 126, 100, 126), (126, 140, 126, 138)]
    for flat_n, want in ((1, 2), (2, 1)):
        rows = peak + [(138, 138, 138, 138)] * flat_n + [(138, 138, 130, 132), (132, 132, 132, 132)]
        assert len(run(rows)["legs"]) == want


def test_broken_prices_are_missing_bars():
    for x in (0, -1, 1e-320, float("inf"), float("nan"), None, "x"):
        assert L.replay(T0, 125.0, [{"t": T0, "o": x}])["legs"] == []
