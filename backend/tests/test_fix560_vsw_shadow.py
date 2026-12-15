"""Fix 560 거래량 폭발 윗꼬리 SHORT(2Z 표시 자리) 그림자 — 판정·재생 순수 함수 + 워커(주문 없음).

운영 창(마감 4시간봉 300개) ↔ 연구 전 기간 신호·청산 일치는 scripts/entry_condition_study/vsw_live_parity_2026_12_15.py 로 실자료에서 잰다
(12/15: 80종목 신호 1,452 · 불일치 0 · 재생 불일치 0)."""
from __future__ import annotations

from decimal import Decimal

import pytest

from app.services import vsw as V

H1, H4 = V.H1, V.H4
T0 = 20802 * 86_400_000
NOW = T0 + H4 + 29 * 60_000          # 04:29 UTC


def _flat(n=60, t_end=T0):
    """평평한 봉 n개(맨 끝 = t_end 에 시작하는 마감 봉)."""
    return [{"t": t_end - (n - 1 - i) * H4, "o": 1.0, "h": 1.01, "l": 0.99, "c": 1.0, "v": 100.0} for i in range(n)]


def _spike(bars, i, vol=2000.0, high=1.5, close=1.12, open_=1.0):
    """i 봉을 2Z 모양으로: 거래량 ×20 · 볼밴 상단 크게 뚫은 윗꼬리 · 상승 마감(RSI6 과열)."""
    bars[i] = {**bars[i], "o": open_, "h": high, "l": open_ * 0.99, "c": close, "v": vol}
    return bars


# ── 순수 함수 ──
def test_rsi6_matches_study_formula():
    c = [1.0, 1.1, 1.05, 1.2, 1.2, 1.0]
    r = V.rsi6(c)
    ag = al = 0.0
    for i in range(1, len(c)):
        d = c[i] - c[i - 1]
        ag, al = (ag * 5 + max(d, 0)) / 6, (al * 5 + max(-d, 0)) / 6
        assert abs(r[i] - (100 - 100 / (1 + ag / max(al, 1e-12)))) < 1e-9
    assert r[0] == 0.0


def test_signal_on_2z_shape_and_each_condition_blocks():
    b = _spike(_flat(), 59)
    assert set(V.last_bar_signals(b)) == {"vsw"}
    s = V.last_bar_signals(b)["vsw"]
    assert s["signal_ts"] == T0 and abs(s["stop"] - 1.5 * 1.05) < 1e-12
    assert not V.last_bar_signals(_spike(_flat(), 59, vol=1000.0))             # 거래량 ×10 < ×15
    assert not V.last_bar_signals(_spike(_flat(), 59, close=1.12, high=1.16))  # 윗꼬리 3.6% < 4%
    assert not V.last_bar_signals(_spike(_flat(), 59, close=0.97, open_=0.98, high=1.5))   # 하락 마감 → RSI6 낮음
    assert set(V.last_bar_signals(_spike(_flat(V.MIN_BARS), V.MIN_BARS - 1))) == {"vsw"}   # 신호 봉 인덱스 40 = 최소
    assert not V.last_bar_signals(_spike(_flat(V.MIN_BARS - 1), V.MIN_BARS - 2))         # 인덱스 39 = 볼밴·거래량 이력 부족


def test_confirm_arm_needs_lower_close_on_next_bar():
    b = _spike(_flat(61, T0), 59)
    b[60] = {**b[60], "c": 1.05}                                               # 다음 봉 종가 < 신호 봉 종가 1.12
    got = V.last_bar_signals(b)
    assert set(got) == {"vswc"} and got["vswc"]["signal_ts"] == b[59]["t"]
    b[60] = {**b[60], "c": 1.2}
    assert not V.last_bar_signals(b)


def test_replay_order_and_roi():
    e, sl = 1.0, 1.2
    hrs = [{"t": T0 + k * H1, "o": 1.0, "h": 1.01, "l": 0.99, "c": 1.0} for k in range(5)]
    assert V.replay("vsw", T0, e, sl, hrs) is None                               # 아직 안 닫힘
    hit = hrs + [{"t": T0 + 5 * H1, "o": 1.0, "h": 1.25, "l": 0.8, "c": 1.0}]  # 같은 봉에 손절·익절 → 손절 먼저(연구와 같음)
    z = V.replay("vsw", T0, e, sl, hit)
    assert z["why"] == "손절" and z["px"] == 1.2 and abs(z["roi"] - (-40 - 0.4)) < 1e-9 and z["t"] == T0 + 5 * H1
    gap = hrs + [{"t": T0 + 5 * H1, "o": 0.8, "h": 0.81, "l": 0.7, "c": 0.75}]  # 익절가 아래로 갭 → 시가
    z = V.replay("vsw", T0, e, sl, gap)
    assert z["why"] == "익절" and z["px"] == 0.8 and abs(z["roi"] - (40 - 0.4)) < 1e-9
    late = [{"t": T0 + k * H1, "o": 1.0, "h": 1.01, "l": 0.99, "c": 1.0} for k in range(241)]
    z = V.replay("vsw", T0, e, sl, late)
    assert z["why"] == "기한" and z["t"] == T0 + 240 * H1
    assert V.replay("vsw", T0 + H1, e, sl, hrs) is None                          # 첫 봉이 진입 시각이 아님


# ── 워커 ──
@pytest.fixture()
def env(monkeypatch):
    from sqlalchemy import BigInteger, create_engine
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import Session
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    import app.integrations.binance.client as BCm
    import app.services.notification_service as N
    import app.services.pump_flip_live as PL
    from app.workers import vsw_short_worker as WK
    from app.workers import pump_flip_worker as W

    @compiles(BigInteger, "sqlite")
    def _bi(t, c, **kw):   # noqa: ANN001
        return "INTEGER"
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Row.__table__.create(eng)
    s = {"set": {}, "k": {}, "ban": 0, "calls": [], "tg": [], "redis": {}, "drop": set(), "tick": ["XUSDT", "YUSDT", "ABCBUSD"]}
    monkeypatch.setattr(WK, "SessionLocal", lambda: Session(eng))
    monkeypatch.setattr(WK, "PACE_S", 0)
    monkeypatch.setattr(W, "_setting", lambda db, k, d: s["set"].get(k, d))
    monkeypatch.setattr(W, "_now_ms", lambda: NOW)
    monkeypatch.setattr(BCm, "get_ip_ban_remaining_sec", lambda: s["ban"])
    monkeypatch.setattr(PL, "non_coin_symbols", lambda db, syms: {x for x in syms if x in s["drop"]})

    class BC:
        def __init__(self, **kw): assert not kw["api_key"] and not kw["api_secret"]

        def get_24hr_ticker(self):
            return [{"symbol": x} for x in s["tick"]]

        def get_klines(self, symbol, interval, limit, start_time=None):
            s["calls"].append((symbol, interval, limit))
            b = [x for x in s["k"].get((symbol, interval), []) if x["t"] <= NOW]
            b = [x for x in b if x["t"] >= start_time][:limit] if start_time is not None else b[-limit:]
            return [[x["t"], *(str(x[q]) for q in "ohlcv"), 0] for x in b]
    monkeypatch.setattr(BCm, "BinanceClient", BC)

    class FR:
        def setex(self, k, ttl, v): s["redis"][k] = v
    monkeypatch.setattr("app.core.redis_client.get_redis_client", lambda: FR())
    monkeypatch.setattr(N, "NotificationService", lambda db: type("S", (), {"send_system_alert": lambda self, title, body: s["tg"].append((title, body))})())
    for sym in ("XUSDT", "YUSDT"):
        s["k"][(sym, "4h")] = _flat(80) + [{"t": T0 + H4, "o": 1.1, "h": 1.1, "l": 1.1, "c": 1.1, "v": 1.0}]   # 마지막 = 04:00 진행 중
    _spike(s["k"][("XUSDT", "4h")], 79)

    def rows():
        with Session(eng) as db:
            return [(r.mode, r.symbol, r.status, float(r.entry_price), int(r.entry_ts), r.exit_reason, None if r.roi_pct is None else float(r.roi_pct),
                     float(r.sl_price), float(r.tp_price)) for r in db.query(Row).order_by(Row.id)]
    s["rows"], s["Row"], s["Session"], s["eng"], s["WK"] = rows, Row, Session, eng, WK
    return s


def test_worker_off(env):
    env["set"]["vsw_mode"] = "off"
    assert env["WK"].run_vsw_short_once()["skipped"] == "off" and not env["calls"]


def test_worker_opens_once_quiet_by_default(env):
    r = env["WK"].run_vsw_short_once()
    rs = env["rows"]()
    assert r["universe"] == 2 and r["sig"] == {"vsw": 1, "vswc": 0} and r["opened"] == 1 and not env["tg"]
    m, sym, stt, ep, ets, _, _, sl, tp = rs[0]
    assert (m, sym, stt, ep, ets) == ("vsw", "XUSDT", "OPEN", 1.1, T0 + H4) and abs(sl - 1.575) < 1e-9 and abs(tp - 0.935) < 1e-9
    assert env["WK"].run_vsw_short_once()["opened"] == 0 and len(env["rows"]()) == 1     # :59 따라잡기 — 다시 안 엶
    assert "vsw:last" in env["redis"]


def test_worker_telegram_when_on(env):
    env["set"]["vsw_telegram"] = "1"
    env["WK"].run_vsw_short_once()
    assert len(env["tg"]) == 1 and "🔴 다음 봉 시가 SHORT XUSDT 1.1" in env["tg"][0][1]


def test_worker_skips_entry_above_stop(env):
    env["k"][("XUSDT", "4h")][-1]["o"] = 1.6                                    # 진입가 ≥ 손절 1.575 → 연구처럼 건너뜀
    r = env["WK"].run_vsw_short_once()
    assert r["sig"]["vsw"] == 1 and r["above_stop"] == 1 and r["opened"] == 0 and not env["rows"]()


def test_worker_needs_live_bar_right_after(env):
    for sym in ("XUSDT", "YUSDT"):
        env["k"][(sym, "4h")] = env["k"][(sym, "4h")][:-1]                       # 진행 중 봉 없음 → 진입 시가 모름
    assert env["WK"].run_vsw_short_once()["opened"] == 0


def test_worker_fetches_window_plus_live(env, monkeypatch):
    seen = []
    monkeypatch.setattr(env["WK"].V, "last_bar_signals", lambda bars: seen.append(len(bars)) or {})
    for sym in ("XUSDT", "YUSDT"):
        env["k"][(sym, "4h")] = _flat(400) + [{"t": T0 + H4, "o": 1.0, "h": 1.0, "l": 1.0, "c": 1.0, "v": 1.0}]
    env["WK"].run_vsw_short_once()
    assert set(seen) == {300} and {c[2] for c in env["calls"] if c[1] == "4h"} == {301}


def test_worker_closes_open_rows_and_isolates_errors(env, monkeypatch):
    from app.workers.pump_flip_worker import _dt
    ts = T0 - 10 * H1
    with env["Session"](env["eng"]) as db:
        for sym in ("PUSDT", "ZUSDT"):
            db.add(env["Row"](mode="vsw", symbol=sym, side="SHORT", signal_ts=ts - H4, entry_ts=ts, entry_price=Decimal("10"), sl_price=Decimal("10.5"),
                              tp_price=Decimal("8.5"), status="OPEN", opened_at=_dt(ts)))
        db.commit()
    for sym in ("PUSDT", "ZUSDT"):
        env["k"][(sym, "1h")] = [{"t": ts + i * H1, "o": 10, "h": 10.7 if i == 3 else 10.1, "l": 9.9, "c": 10, "v": 1} for i in range(4)]
    real = env["WK"].V.replay
    monkeypatch.setattr(env["WK"].V, "replay", lambda m, t, e, sl, hrs: (_ for _ in ()).throw(ZeroDivisionError()) if env["calls"][-1][0] == "PUSDT" else real(m, t, e, sl, hrs))
    r = env["WK"].run_vsw_short_once()
    st_ = {z[1]: z for z in env["rows"]() if z[1] in ("PUSDT", "ZUSDT")}
    assert r["closed"] == 1 and st_["PUSDT"][2] == "OPEN" and st_["ZUSDT"][2] == "CLOSED" and st_["ZUSDT"][5] == "손절"
    assert abs(st_["ZUSDT"][6] - ((10 - 10.5) / 10 * 200 - 0.4)) < 1e-6 and r["opened"] == 1


def test_worker_one_symbol_error_does_not_block_others(env, monkeypatch):
    _spike(env["k"][("YUSDT", "4h")], 79)
    n = {"k": 0}
    from app.workers import btc_weak_short_worker as BW
    orig = BW._taken

    def flaky(db, mode, sym, ts):
        n["k"] += 1
        if n["k"] == 1:
            raise RuntimeError("boom")
        return orig(db, mode, sym, ts)
    monkeypatch.setattr(BW, "_taken", flaky)
    r = env["WK"].run_vsw_short_once()
    assert r["failed"] == 1 and r["opened"] == 1 and r["skipped"] is None


def test_worker_bad_open_row_isolated(env):
    from app.workers.pump_flip_worker import _dt
    ts = T0 - 10 * H1
    with env["Session"](env["eng"]) as db:
        for sym in ("PUSDT", "ZUSDT"):
            db.add(env["Row"](mode="vsw", symbol=sym, side="SHORT", signal_ts=ts - H4, entry_ts=ts, entry_price=Decimal("10"), sl_price=Decimal("10.5"),
                              tp_price=Decimal("8.5"), status="OPEN", opened_at=_dt(ts)))
        db.commit()
    env["k"][("ZUSDT", "1h")] = [{"t": ts + i * H1, "o": 10, "h": 10.7 if i == 3 else 10.1, "l": 9.9, "c": 10, "v": 1} for i in range(4)]
    real = env["WK"]._hours
    env["WK"]._hours = lambda f, sym, t, now: (_ for _ in ()).throw(ValueError("bad ts")) if sym == "PUSDT" else real(f, sym, t, now)
    try:
        r = env["WK"].run_vsw_short_once()
    finally:
        env["WK"]._hours = real
    assert r["closed"] == 1 and r["opened"] == 1 and r["skipped"] is None


def test_worker_ban_mid(env, monkeypatch):
    seq = iter([0, 0, 5])
    import app.integrations.binance.client as BCm
    monkeypatch.setattr(BCm, "get_ip_ban_remaining_sec", lambda: next(seq, 5))
    assert env["WK"].run_vsw_short_once()["skipped"] in ("ip_ban_mid", "ip_ban")


def test_worker_no_order_imports_and_registered():
    import ast, pathlib
    root = pathlib.Path(__file__).resolve().parents[1] / "app"
    for f in ("workers/vsw_short_worker.py", "services/vsw.py"):
        mods = {n.module for n in ast.walk(ast.parse((root / f).read_text(encoding="utf-8"))) if isinstance(n, ast.ImportFrom)}
        assert not any(m and any(k in m for k in ("execution", "strategy_instance", "exchange_account", "surge_ladder", "crypto", "order")) for m in mods)
    src = (root / "workers/scheduler_runner.py").read_text(encoding="utf-8")
    assert 'guarded_job("vsw_short"' in src and 'minute="29,59"' in src
    from app.integrations.binance import weight_priority as WP
    assert "vsw_short" in WP.LOW_PRIORITY_CALLERS


def test_runtime_imports_without_numpy():
    import pathlib, subprocess, sys
    code = ("import sys; sys.modules['numpy'] = None\n"
            "from app.services import vsw\nfrom app.workers import vsw_short_worker\n"
            "b = [{'t': i * 14400000, 'o': 1.0, 'h': 1.01, 'l': 0.99, 'c': 1.0, 'v': 1e6} for i in range(150)]\n"
            "print(vsw.last_bar_signals(b))")
    r = subprocess.run([sys.executable, "-c", code], cwd=pathlib.Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-800:]
    assert r.stdout.strip() == "{}"
