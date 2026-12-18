"""Fix 569 급등 꺾임 SHORT 그림자 4갈래 — 판정 순수 함수 + 워커(주문 없음).

CLOUSDT 12/16~12/18 실제 봉(tests/data/clousdt_2026_12_19.json · 공개 시세)으로 사장님이 고른 두 상자를 고정한다:
  A(정점 다이버전스) 12/17 01시 KST 봉 · T(꺾임) 12/17 09시 KST 봉 · tpkB 12/17 22시 KST 0.053515 체결(상자 ②)."""
from __future__ import annotations

import json
import math
import os
from decimal import Decimal

import pytest

from app.services import turn_peak as T

H1, H4 = T.H1, T.H4
DATA = json.load(open(os.path.join(os.path.dirname(__file__), "data", "clousdt_2026_12_19.json"), encoding="utf-8"))
B4 = [dict(zip("tohlcv", x)) for x in DATA["h4"]]
HRS = [dict(zip("tohlcv", x)) for x in DATA["h1"]]
SIG_A = 1797436800000          # 12/16 16:00 UTC = 12/17 01시 KST 봉
SIG_T = 1797465600000          # 12/17 00:00 UTC = 12/17 09시 KST 봉


def _upto(t):
    return [b for b in B4 if b["t"] <= t]


# ── 순수 함수: CLO 실제 봉 ──
def test_constants():
    assert (T.RISE, T.RSI_HI, T.VOL_X, T.LB_T, T.LB_A, T.BUMP7, T.DROP_B, T.BUMP_B, T.WIN4, T.MIN_D, T.MAX_D, T.DAYS) == \
        (1.5, 90.0, 10.0, 6, 4, 0.07, 0.20, 0.10, 60, 0.015, 0.40, 10)
    assert all(len(m) <= 8 for m in T.MODES + tuple(T.WAIT.values())) and not set(T.MODES) & set(T.WAIT.values())


def test_clo_box1_zone_a_and_turn_bar():
    fired = {b["t"]: T.signals(_upto(b["t"])) for b in B4[-20:]}
    first_a = min(t for t, s in fired.items() if "A" in s)
    first_t = min(t for t, s in fired.items() if "T" in s)
    assert first_a == SIG_A and first_t == SIG_T
    a, t = fired[SIG_A]["A"], fired[SIG_T]["T"]
    assert a["close"] == 0.06403 and t["close"] == 0.06477
    assert abs(t["stop"] - 0.07212 * 1.02) < 1e-12                              # 7일 고점 × 1.02 < 종가 × 1.25


def test_clo_box2_tpkB_and_tpk7():
    sig = T.signals(_upto(SIG_T))["T"]
    hrs = [h for h in HRS if h["t"] >= SIG_T + H4]
    now = HRS[-1]["t"] + H1
    b = T.limit_fill("tpkB", sig, hrs, now)
    assert b["state"] == "fill" and b["t"] == 1797512400000 and abs(b["px"] - 0.04865 * 1.10) < 1e-12   # 12/17 22시 KST
    assert T.limit_fill("tpk7", sig, hrs, now) == {"state": "wait"}            # 0.0693 까지 안 올랐다
    assert T.limit_fill("tpk7", sig, hrs, SIG_T + H4 + 60 * H4) == {"state": "wait"}   # 기한은 지났지만 시세가 덜 옴 → 만료로 끝내지 않음
    full = hrs + [_h(hrs[-1]["t"] + k * H1, o=0.05, h=0.05, l=0.05, c=0.05) for k in range(1, 240)]
    assert T.limit_fill("tpk7", sig, full, SIG_T + H4 + 60 * H4) == {"state": "expired"}


# ── 순수 함수: 규칙 ──
def _h(t, o=1.0, h=1.0, l=1.0, c=1.0):  # noqa: E741
    return {"t": t, "o": o, "h": h, "l": l, "c": c, "v": 1.0}


def test_levels():
    sl, d = T.levels(1.0, 1.2)
    assert abs(d - 0.2) < 1e-12 and abs(sl - 1.2) < 1e-12
    sl, d = T.levels(1.0, 1.001)
    assert d == 0.015 and abs(sl - 1.015) < 1e-12                               # 하한 1.5% 로 손절을 다시 잡는다
    assert T.levels(1.0, 1.41) is None and T.levels(1.0, 1.4) is not None      # 40% 초과 = 없음
    for px, st in ((1.0, 1.0), (1.1, 1.0), (0.0, 1.0), (-1.0, 1.0), (math.nan, 1.0), (1.0, math.inf), (1e308, 1.5e308)):
        assert T.levels(px, st) is None


def test_limit_fill_tpk7_rules():
    sig = {"signal_ts": 0, "close": 1.0, "stop": 1.3}
    t0 = H4
    hrs = [_h(t0 + k * H1, h=1.05) for k in range(10)] + [_h(t0 + 10 * H1, o=1.08, h=1.09)]
    z = T.limit_fill("tpk7", sig, hrs, t0 + 11 * H1)
    assert z == {"state": "fill", "t": t0 + 10 * H1, "px": 1.08}               # 시가가 지정가 위 → 시가에 체결
    hrs[-1] = _h(t0 + 10 * H1, o=1.0, h=1.07)
    assert T.limit_fill("tpk7", sig, hrs, t0 + 11 * H1)["px"] == pytest.approx(1.07)
    assert T.limit_fill("tpk7", {**sig, "stop": 1.07}, hrs, t0)["state"] == "none"   # 지정가 ≥ 손절
    late = [_h(t0 + 240 * H1, h=2.0)]
    assert T.limit_fill("tpk7", sig, late, t0 + 241 * H1)["state"] == "expired"     # 기한(60×4시간) 뒤 닿음 = 무효
    assert T.limit_fill("tpk7", sig, [], t0)["state"] == "wait"
    assert T.replay(0, 1e-300, 1e-300 * 1.1, 0.1, [_h(0, l=1e300, h=1e-301)]) is None   # 넘침 = 아직 안 끝남(예외 없음)
    for bad in ({}, {"signal_ts": 0, "close": math.nan, "stop": 1.3}, {"signal_ts": 0, "close": 1.0, "stop": 0.9}):
        assert T.limit_fill("tpk7", bad, hrs, t0)["state"] == "none"
    assert T.limit_fill("x", sig, hrs, t0)["state"] == "none"


def test_limit_fill_tpkB_rules():
    sig = {"signal_ts": 0, "close": 1.0, "stop": 1.3}
    t0 = H4
    quiet = [_h(t0 + k * H1, c=0.9) for k in range(8)]
    assert T.limit_fill("tpkB", sig, quiet, t0 + 8 * H1) == {"state": "wait"}   # −10% 는 급락 아님
    drop = quiet + [_h(t0 + (8 + k) * H1, c=0.8) for k in range(4)]             # 3번째 4시간봉 종가 0.8 = −20%
    assert T.limit_fill("tpkB", sig, drop, t0 + 12 * H1) == {"state": "wait"}   # 무장(지정가 0.88) · 아직 반등 없음
    up = drop + [_h(t0 + 12 * H1, o=0.85, h=0.89)]
    z = T.limit_fill("tpkB", sig, up, t0 + 13 * H1)
    assert z["state"] == "fill" and z["t"] == t0 + 12 * H1 and z["px"] == pytest.approx(0.88)
    inside = drop[:-1] + [_h(t0 + 11 * H1, c=0.8, h=0.95)]                     # 급락 봉 안의 고가는 체결로 안 본다(봉 마감 뒤부터)
    assert T.limit_fill("tpkB", sig, inside, t0 + 12 * H1)["state"] == "wait"
    assert T.limit_fill("tpkB", sig, quiet, t0 + 60 * H4)["state"] == "wait"      # 시세가 덜 옴 → 아직 만료 아님
    ten = [_h(t0 + k * H1, c=0.9) for k in range(240)]
    assert T.limit_fill("tpkB", sig, ten, t0 + 60 * H4)["state"] == "expired"     # 10일 다 봤는데 급락 없음
    gap = quiet[:2] + quiet[3:] + [_h(t0 + (8 + k) * H1, c=0.8) for k in range(4)]   # 1시간봉 빠진 4시간 묶음은 버림
    assert T.limit_fill("tpkB", sig, gap, t0 + 12 * H1)["state"] == "wait"
    assert T.limit_fill("tpkB", {**sig, "stop": 0.88}, up, t0 + 13 * H1)["state"] == "none"


def test_replay_step_lock_and_order():
    e, sl, d = 1.0, 1.1, 0.1
    hrs = [_h(0, l=0.95, h=1.0), _h(H1, l=0.79, h=0.9), _h(2 * H1, o=0.85, h=0.91, l=0.85)]
    z = T.replay(0, e, sl, d, hrs)
    assert z["why"] == "손절" and z["px"] == pytest.approx(0.9) and z["roi"] == pytest.approx(20 - 0.4)   # m=2 → 손절 0.9
    assert T.replay(0, e, sl, d, hrs[:2]) is None
    same = [_h(0, l=0.7, h=1.2)]
    assert T.replay(0, e, sl, d, same)["px"] == pytest.approx(1.1)              # 같은 봉 = 손절 먼저
    first = [_h(0, l=0.75, h=1.0), _h(H1, h=0.95, l=0.94)]
    assert T.replay(0, e, sl, d, first, limit_entry=True) is None               # 지정가 첫 봉 저가는 잠금에 안 씀
    assert T.replay(0, e, sl, d, first)["why"] == "손절"                          # 시가 진입이면 첫 봉부터 잠금(0.8 → 다음 봉 0.95 손절)
    gap = [_h(0, o=1.0)] + [_h(k * H1) for k in range(1, 240)] + [_h(240 * H1, o=0.97)]
    z = T.replay(0, e, sl, d, gap)
    assert z["why"] == "기한" and z["px"] == 0.97
    assert T.replay(H1, e, sl, d, hrs) is None and T.replay(0, math.nan, sl, d, hrs) is None and T.replay(0, e, sl, 0, hrs) is None


def test_signals_rejects_short_or_bad_input():
    assert T.signals(B4[:59]) == {}
    bad = [dict(b) for b in _upto(SIG_T)]
    bad[-1]["c"] = math.nan
    assert T.signals(bad) == {}
    bad[-1]["c"] = 0.0
    assert T.signals(bad) == {}


def test_turn_each_condition_blocks():
    b = T.indicators(_upto(SIG_T))
    ex = T.extras(b)
    i = len(b) - 1
    assert T.is_turn(b, i, ex)
    obv, cci, vx = ex
    for mut in (lambda bb, e: bb[i].update(rsi6=91.0),                          # RSI 아직 90 위
                lambda bb, e: bb[i].update(hist=bb[i - 1]["hist"] + 1),          # MACD 막대 안 줄어듦
                lambda bb, e: bb[i].update(c=bb[i]["o"] + 1e-9),                 # 양봉
                lambda bb, e: e[1].__setitem__(i, 1e9),                          # CCI 안 내려감
                lambda bb, e: e[0].__setitem__(i, 1e18),                         # OBV 안 내려감
                lambda bb, e: [e[2].__setitem__(k, 1.0) for k in range(i - 6, i + 1)],   # 거래량 폭발 없음
                lambda bb, e: bb[i - 13].update(c=bb[i - 1]["c"])):              # 상승 1.5배 미만
        bb = [dict(x) for x in b]
        e = (list(obv), list(cci), list(vx))
        mut(bb, e)
        assert not T.is_turn(bb, i, e)


# ── 워커 ──
NOW = SIG_T + H4 + 44 * 60_000            # 12/17 04:44 UTC (4시간봉 마감 시간)


@pytest.fixture()
def env(monkeypatch):
    from sqlalchemy import BigInteger, create_engine
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import Session
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    import app.integrations.binance.client as BCm
    import app.services.notification_service as N
    import app.services.pump_flip_live as PL
    from app.workers import turn_peak_worker as WK
    from app.workers import pump_flip_worker as W

    @compiles(BigInteger, "sqlite")
    def _bi(t, c, **kw):   # noqa: ANN001
        return "INTEGER"
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Row.__table__.create(eng)
    s = {"set": {"scan_source": "rest"}, "now": NOW, "ban": 0, "calls": [], "tg": [], "redis": {}, "tick": ["CLOUSDT", "ABCBUSD"]}
    monkeypatch.setattr(WK, "SessionLocal", lambda: Session(eng))
    monkeypatch.setattr(WK, "PACE_S", 0)
    monkeypatch.setattr(W, "_setting", lambda db, k, d: s["set"].get(k, d))
    monkeypatch.setattr(W, "_now_ms", lambda: s["now"])
    monkeypatch.setattr(BCm, "get_ip_ban_remaining_sec", lambda: s["ban"])
    monkeypatch.setattr(PL, "non_coin_symbols", lambda db, syms: set())

    class BC:
        def __init__(self, **kw): assert not kw["api_key"] and not kw["api_secret"]

        def get_24hr_ticker(self):
            return [{"symbol": x} for x in s["tick"]]

        def get_klines(self, symbol, interval, limit, start_time=None):
            s["calls"].append((symbol, interval, limit, start_time))
            src = {"4h": B4, "1h": HRS}[interval] if symbol == "CLOUSDT" else []
            b = [x for x in src if x["t"] <= s["now"]]
            b = [x for x in b if x["t"] >= start_time][:limit] if start_time is not None else b[-limit:]
            return [[x["t"], *(str(x[q]) for q in "ohlcv"), 0] for x in b]
    monkeypatch.setattr(BCm, "BinanceClient", BC)

    class FR:
        def setex(self, k, ttl, v): s["redis"][k] = v
    monkeypatch.setattr("app.core.redis_client.get_redis_client", lambda: FR())
    monkeypatch.setattr(N, "NotificationService", lambda db: type("S", (), {"send_system_alert": lambda self, title, body: s["tg"].append((title, body))})())

    def rows():
        with Session(eng) as db:
            return {(r.mode): (r.status, float(r.entry_price), int(r.entry_ts), r.exit_reason, float(r.sl_price), float(r.tp_price),
                               None if r.roi_pct is None else float(r.roi_pct)) for r in db.query(Row).order_by(Row.id)}
    s["rows"], s["WK"], s["Session"], s["eng"], s["Row"] = rows, WK, Session, eng, Row
    return s


def test_worker_turn_signal_opens_tpk0_and_waits(env):
    r = env["WK"].run_turn_peak_once()
    rs = env["rows"]()
    assert r["scan"] and r["sig"] == 1 and r["opened"] == 1 and r["waiting"] == 2 and not env["tg"]
    st, ep, ets, _, sl, _, _ = rs["tpk0"]
    assert (st, ets) == ("OPEN", SIG_T + H4) and ep == 0.06478 and abs(sl - 0.07212 * 1.02) < 1e-9
    assert rs["tpk7w"][0] == "WAIT" and abs(rs["tpk7w"][5] - 0.06477 * 1.07) < 1e-9
    assert rs["tpkBw"][0] == "WAIT" and abs(rs["tpkBw"][5] - 0.06477 * 0.8) < 1e-9
    assert "tpkA" not in rs and "turnpk:last" in env["redis"]
    assert env["WK"].run_turn_peak_once()["opened"] == 0 and len(env["rows"]()) == 3     # 다시 돌아도 안 엶


def test_worker_zone_a_at_box1(env):
    env["now"] = SIG_A + H4 + 44 * 60_000
    env["WK"].run_turn_peak_once()
    st, ep, ets, *_ = env["rows"]()["tpkA"]
    assert st == "OPEN" and ets == SIG_A + H4 and ep == 0.06404                 # 다음 봉 시가


def test_worker_tpkB_fills_in_box2_later(env):
    env["WK"].run_turn_peak_once()
    env["now"] = 1797512400000 + H1 + 44 * 60_000                              # 12/17 23:44 KST — 22시 봉 마감 뒤
    r = env["WK"].run_turn_peak_once()
    rs = env["rows"]()
    assert r["filled"] == 1 and not r["scan"]
    st, ep, ets, *_ = rs["tpkB"]
    assert st == "OPEN" and ets == 1797512400000 and abs(ep - 0.053515) < 1e-12
    assert rs["tpkBw"][0] == "CLOSED" and rs["tpkBw"][3] == "체결" and rs["tpk7w"][0] == "WAIT"


def test_worker_off_stops_new_but_closes_open(env):
    env["WK"].run_turn_peak_once()
    env["set"]["turnpk_mode"] = "off"
    env["now"] = 1797512400000 + H1 + 44 * 60_000
    r = env["WK"].run_turn_peak_once()
    rs = env["rows"]()
    assert r["skipped"] == "off" and "filled" not in r and "tpkB" not in rs and rs["tpkBw"][3] == "꺼짐"   # 꺼짐 동안 체결 조건 = 버림(소급 없음)
    # 꺼져도 열린 tpk0 는 닫는다 — CLO 실제 길: 저가 0.04448 로 2배 잠금(손절 ≈ 진입 × (1 − d)) → 12/17 21시 반등 0.0607 에 걸려 이익 청산
    st, ep, _, why, sl, _, roi = rs["tpk0"]
    d = (sl - ep) / ep
    assert r["closed"] == 1 and st == "CLOSED" and why == "손절" and roi == pytest.approx(round(T.roi(ep, ep * (1 - d)), 4), abs=1e-3) and roi > 0


def test_worker_only_scans_after_4h_close(env):
    env["now"] = SIG_T + H4 + H1 + 44 * 60_000
    r = env["WK"].run_turn_peak_once()
    assert not r["scan"] and not any(c[1] == "4h" for c in env["calls"]) and not env["rows"]()


def test_worker_ip_ban_and_telegram(env):
    env["ban"] = 30
    assert env["WK"].run_turn_peak_once()["skipped"] == "ip_ban" and not env["calls"]
    env["ban"] = 0
    env["set"]["turnpk_telegram"] = "1"
    env["WK"].run_turn_peak_once()
    assert len(env["tg"]) == 1 and "꺾임 즉시 SHORT CLOUSDT" in env["tg"][0][1]


def test_report_and_no_order_imports():
    from app.services import pump_flip_daily_report as R
    assert set(R.MODES_T) == set(T.MODES)
    src = open(os.path.join(os.path.dirname(T.__file__), "..", "workers", "turn_peak_worker.py"), encoding="utf-8").read()
    for bad in ("create_order", "place_order", "execution_service", "strategy_instance", "new_order"):
        assert bad not in src
    txt = R.build_report([{"mode": "tpk0", "symbol": "CLOUSDT", "status": "OPEN", "entry_ts": NOW - H1, "entry_price": 0.06478}], NOW)
    assert "급등 꺾임 SHORT 4갈래" in txt and "꺾임 즉시(tpk0)" in txt


def test_zone_a_each_condition_blocks():
    b = T.indicators(_upto(SIG_A))
    ex = T.extras(b)
    i = len(b) - 1
    assert T.is_zone_a(b, i, ex)
    obv, cci, vx = ex
    for mut in (lambda bb, e: bb[i].update(rsi6=89.9),                          # 이번 RSI 90 아래
                lambda bb, e: bb[i - 1].update(rsi6=None),                       # 직전 RSI 없음 = 0
                lambda bb, e: [e[2].__setitem__(k, 9.9) for k in range(i - 3, i)],   # 직전 3봉 거래량 폭발 없음
                lambda bb, e: e[2].__setitem__(i, 1e9) or [e[2].__setitem__(k, 1.0) for k in range(i - 3, i)],   # 이번 봉 폭발은 안 셈
                lambda bb, e: e[1].__setitem__(i, 1e9),                          # CCI 안 내려감
                lambda bb, e: [e[1].__setitem__(k, None) for k in range(i - 4, i)],   # 비교할 CCI 없음 = 거짓
                lambda bb, e: e[0].__setitem__(i, 1e18),                         # OBV 안 내려감
                lambda bb, e: [bb[k].update(h=bb[k]["h"] * 0.5) for k in range(i - 3, i + 1)]):   # 7일 고점 근처 아님
        bb = [dict(x) for x in b]
        e = (list(obv), list(cci), list(vx))
        mut(bb, e)
        assert not T.is_zone_a(bb, i, e)


def test_stop_uses_close_cap_when_smaller():
    b = [dict(x) for x in T.indicators(_upto(SIG_T))]
    i = len(b) - 1
    b[i - 5]["h"] = b[i]["c"] * 3                                                # 7일 고점 ×1.02 > 종가 ×1.25
    assert T.stop_price(b, i) == pytest.approx(b[i]["c"] * 1.25)


def test_tpkB_first_breakdown_and_armed_window():
    sig = {"signal_ts": 0, "close": 1.0, "stop": 1.3}
    t0 = H4
    cs = [0.9] * 4 + [0.8] * 4 + [0.7] * 4
    hrs = [_h(t0 + k * H1, o=c, h=c, l=c, c=c) for k, c in enumerate(cs)]
    z = T.limit_fill("tpkB", sig, hrs + [_h(t0 + 12 * H1, o=0.8, h=0.881)], t0 + 13 * H1)   # 0.8×1.1 = 0.88000…01
    assert z["state"] == "fill" and z["px"] == pytest.approx(0.88)              # 처음 급락(0.8) 기준 · 더 깊은 0.7 아님
    arm_end = t0 + 2 * H4 + 60 * H4                                              # 급락 봉(2번째 4시간봉) 끝 + 60×4시간
    tail = [_h(t, o=0.8, h=0.8, l=0.8, c=0.8) for t in range(t0 + 12 * H1, arm_end, H1)]
    assert T.limit_fill("tpkB", sig, hrs + tail + [_h(arm_end, h=0.9)], arm_end + H1)["state"] == "expired"   # 기한 봉은 제외
    assert T.limit_fill("tpkB", sig, hrs + tail[:-1] + [_h(arm_end - H1, h=0.9)], arm_end)["state"] == "fill"  # 기한 앞 봉은 포함
    late = [_h(t0 + k * H1, o=0.9, h=0.9, l=0.9, c=0.9) for k in range(240)] + [_h(t0 + 240 * H1 + k * H1, o=0.5, h=0.5, l=0.5, c=0.5) for k in range(4)]
    assert T.limit_fill("tpkB", sig, late, t0 + 244 * H1)["state"] == "expired"   # 61번째 4시간봉 급락은 무장 안 함


def test_bad_bars_never_decide():
    sig = {"signal_ts": 0, "close": 1.0, "stop": 1.3}
    for bad in (math.nan, math.inf, 0.0, -1.0):
        hrs = [_h(H4), {**_h(H4 + H1), "h": bad}]
        assert T.limit_fill("tpk7", sig, hrs, H4 + 300 * H4)["state"] == "wait"
        assert T.limit_fill("tpkB", sig, [{**_h(H4 + k * H1), "c": bad} for k in range(4)], H4 + 300 * H4)["state"] == "wait"
        assert T.replay(0, 1.0, 1.1, 0.1, [_h(0), {**_h(H1), "l": bad}]) is None
    assert T.replay(0, 1.0, 0.9, 0.1, [_h(0)]) is None                          # 손절 ≤ 진입 = 없음


def test_worker_broken_hours_still_force_closed(env, monkeypatch):
    env["WK"].run_turn_peak_once()
    monkeypatch.setattr(env["WK"].BW, "_contig", lambda hrs, step: False)        # 시세가 늘 끊김
    env["now"] = SIG_T + H4 + env["WK"].WAIT_MS + 86_400_000 + H1
    env["WK"].run_turn_peak_once()
    rs = env["rows"]()
    assert rs["tpk7w"][0] == "CLOSED" and rs["tpk7w"][3] == "시세없음" and rs["tpkBw"][3] == "시세없음"


def test_round3_edges():
    sig = {"signal_ts": 0, "close": 1.0, "stop": 1.3}
    flat = [_h(H4 + k * H1, o=0.95, h=0.95, l=0.95, c=0.95) for k in range(240)]
    assert T.limit_fill("tpkB", sig, [{**flat[0], "h": math.nan}] + flat[1:], H4 + 60 * H4)["state"] == "wait"   # 깨진 봉 뒤 만료 아님
    assert T.limit_fill("tpkB", sig, flat, H4 + 60 * H4)["state"] == "expired"
    t7 = [_h(H4 + k * H1, h=1.05) for k in range(240)] + [{**_h(H4 + 240 * H1), "h": math.nan}]
    assert T.limit_fill("tpk7", sig, t7, H4 + 241 * H1)["state"] == "expired"          # 창 밖 깨진 봉은 상관없음
    assert T.limit_fill("tpk7", {**sig, "signal_ts": math.inf}, [], 0) == {"state": "none"}
    b = [{"t": k * H4, "o": 1e308, "h": 1e308, "l": 1e308, "c": 1e308, "v": 1.0} for k in range(12)]
    assert T.extras(b)[1][11] is None                                                  # 넘침 = 값 없음(0 아님)

