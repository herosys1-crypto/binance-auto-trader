"""Fix 558 극단적 이탈 SHORT 그림자 — 갈래 신호·청산 재생 순수 함수 + 워커(주문 없음).

운영 창(마감 4시간봉 300개·맨 끝 봉) ↔ 전 기간 백테스트 일치는 scripts/entry_condition_study/xds_live_parity_2026_12_15.py 로 실자료에서 잰다."""
from __future__ import annotations

from decimal import Decimal

import numpy as np
import pytest

from app.services.xds import engine as XE, indicators as XI, shadow as XS

H1, H4 = XS.H1, XS.H4
T0 = 20802 * 86_400_000
NOW = T0 + H4 + 23 * 60_000          # 04:23 UTC


def _pump_bars(n=200, pump_at=150, seed=1, t_end=T0):
    r = np.random.default_rng(seed); c = [1.0]
    for i in range(1, n):
        c.append(c[-1] * (1.18 if pump_at <= i < pump_at + 4 else 0.975 if pump_at + 4 <= i < pump_at + 30 else 1 + r.normal(0, 0.004)))
    c = np.array(c); o = np.concatenate([[c[0]], c[:-1]]); h = np.maximum(o, c) * 1.004; l = np.minimum(o, c) * 0.996
    h[pump_at + 4] = c[pump_at + 3] * 1.25
    v = np.full(n, 1e6) * (1 + r.random(n) * 0.2); v[pump_at:pump_at + 5] *= [8, 15, 25, 30, 20]
    t0 = t_end - (n - 1) * H4
    return [{"t": t0 + k * H4, "o": o[k], "h": h[k], "l": l[k], "c": c[k], "v": v[k]} for k in range(n)]


# ── 갈래 정의 ──
def test_arms_are_paper_and_rr_off():
    for arm in XS.MODES:
        cfg = XS.arm_cfg(arm)
        assert cfg["mode"] == "paper" and cfg["filters"]["min_rr"] == 0 and len(arm) <= 8
    assert XS.arm_cfg("xdsC")["wick_based_extension"] is True and XS.arm_cfg("xdsA")["risk"]["stop_atr"] == 0.5
    assert set(XS.LOUD) <= set(XS.MODES)


def test_last_bar_signals_match_engine_on_last_bar():
    """맨 끝 봉의 갈래 신호 = 같은 설정으로 엔진을 돌렸을 때 그 봉 신호(막힘 없음 · 플래그 조건)."""
    bars = _pump_bars()
    t = np.array([b["t"] for b in bars]); a = np.array([[b[k] for k in "ohlcv"] for b in bars])
    found = 0
    for cut in range(XS.MIN_BARS, len(bars) + 1):
        got = XS.last_bar_signals(bars[:cut], {})
        for arm, (st, ov, flag) in XS.ARMS.items():
            cfg = XS.arm_cfg(arm)
            sig = XE.run(XI.compute(*a[:cut].T, wick_based=bool(cfg["wick_based_extension"])), t[:cut], cfg, {"btc_ret24": np.full(cut, np.nan)})[0]
            want = [s for s in sig if s["i"] == cut - 1 and s["strategy"] == st and not s["blocked"] and (not flag or s["exh_flags"].get(flag))]
            assert (arm in got) == bool(want)
            if want:
                found += 1
                assert got[arm]["stop"] == pytest.approx(want[0]["event_high"] + want[0]["atr"] * cfg["risk"]["stop_atr"])
                assert got[arm]["signal_ts"] == bars[cut - 1]["t"]
    assert found >= 1                                              # 합성 급등에서 적어도 한 갈래는 신호


def test_last_bar_signals_short_or_btc_pump():
    assert XS.last_bar_signals(_pump_bars()[:XS.MIN_BARS - 1], {}) == {}
    bars = _pump_bars()
    sig = {c: XS.last_bar_signals(bars[:c], {}) for c in range(XS.MIN_BARS, len(bars) + 1)}
    cut = next(c for c, v in sig.items() if v)
    btc = {b["t"]: 100.0 for b in bars}; btc[bars[cut - 1]["t"]] = 110.0     # BTC 24시간 +10% → 「BTC 급상승」 필터
    assert XS.last_bar_signals(bars[:cut], btc) == {}


def test_entry_check_and_replay():
    assert not XS.entry_check("xdsA", 10.0, 9.0)["ok"]                    # 손절이 진입가 아래
    ok = XS.entry_check("xdsA", 10.0, 10.5)
    assert ok["ok"] and ok["R"] == pytest.approx(10.5 - 10 * (1 - XS.arm_cfg("xdsA")["risk"]["slippage"]))
    ts = T0
    hrs = [{"t": ts + k * H1, "o": 10.0, "h": 10.6 if k == 2 else 10.1, "l": 9.9, "c": 10.0, "v": 1} for k in range(5)]
    z = XS.replay("xdsA", ts, 10.5, 0.2, hrs)
    assert z["why"] == "손절" and z["R"] < -0.9 and z["roi"] < 0 and z["t"] == ts + 2 * H1
    assert XS.replay("xdsA", ts, 10.5, 0.2, hrs[:2]) is None              # 아직 열림
    assert XS.replay("xdsA", ts + H1, 10.5, 0.2, hrs) is None             # 첫 봉이 진입 시각이 아님


def test_replay_time_stop_after_hold():
    ts = T0; n = 60 * 4 + 2
    hrs = [{"t": ts + k * H1, "o": 10.0, "h": 10.05, "l": 9.95, "c": 10.0, "v": 1} for k in range(n)]
    z = XS.replay("xdsC", ts, 11.0, 0.2, hrs)
    assert z["why"] == "시간 손절" and z["t"] == ts + 60 * H4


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
    from app.workers import xds_short_worker as WK
    from app.workers import pump_flip_worker as W

    @compiles(BigInteger, "sqlite")
    def _bi(t, c, **kw):   # noqa: ANN001
        return "INTEGER"
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Row.__table__.create(eng)
    s = {"set": {}, "k": {}, "ban": 0, "calls": [], "tg": [], "redis": {}, "sig": {}, "drop": set(), "tick": ["XUSDT", "YUSDT", "BTCUSDT", "ABCBUSD"]}
    monkeypatch.setattr(WK, "SessionLocal", lambda: Session(eng))
    monkeypatch.setattr(WK, "PACE_S", 0)
    monkeypatch.setattr(W, "_setting", lambda db, k, d: s["set"].get(k, d))
    monkeypatch.setattr(W, "_now_ms", lambda: NOW)
    monkeypatch.setattr(BCm, "get_ip_ban_remaining_sec", lambda: s["ban"])
    monkeypatch.setattr(PL, "non_coin_symbols", lambda db, syms: {x for x in syms if x in s["drop"]})
    monkeypatch.setattr(XS, "last_bar_signals", lambda bars, btc: dict(s["sig"]))

    class BC:
        def __init__(self, **kw): assert not kw["api_key"] and not kw["api_secret"]

        def get_24hr_ticker(self):
            s["calls"].append(("ticker",))
            return [{"symbol": x} for x in s["tick"]]

        def get_klines(self, symbol, interval, limit, start_time=None):
            s["calls"].append((symbol, interval))
            b = [x for x in s["k"].get((symbol, interval), []) if x["t"] <= NOW]
            b = [x for x in b if x["t"] >= start_time][:limit] if start_time is not None else b[-limit:]
            return [[x["t"], *(str(x[q]) for q in "ohlcv"), 0] for x in b]
    monkeypatch.setattr(BCm, "BinanceClient", BC)

    class FR:
        def setex(self, k, ttl, v): s["redis"][k] = v
    monkeypatch.setattr("app.core.redis_client.get_redis_client", lambda: FR())
    monkeypatch.setattr(N, "NotificationService", lambda db: type("S", (), {"send_system_alert": lambda self, title, body: s["tg"].append((title, body))})())
    for sym in ("XUSDT", "YUSDT", "BTCUSDT"):
        s["k"][(sym, "4h")] = [{"t": T0 + H4 - (200 - i) * H4, "o": 2.0, "h": 2.1, "l": 1.9, "c": 2.0, "v": 1} for i in range(201)]   # 마지막 = 04:00 진행 중
    s["k"][("XUSDT", "4h")][-1]["o"] = 1.6

    def rows():
        with Session(eng) as db:
            return [(r.mode, r.symbol, r.status, float(r.entry_price), int(r.entry_ts), r.exit_reason, None if r.roi_pct is None else float(r.roi_pct),
                     float(r.sl_price), None if r.hi7 is None else float(r.hi7)) for r in db.query(Row).order_by(Row.id)]
    s["rows"], s["Row"], s["Session"], s["eng"], s["WK"] = rows, Row, Session, eng, WK
    return s


def _sig(stop=2.2, atr=0.1):   # 1.6 진입이면 2배 청산가 ≈2.38 > 손절×1.05
    return {"signal_ts": T0, "event_high": stop - 0.05, "atr": atr, "stop": stop, "peak_overheat": 88.0, "exhaustion": 75.0}


def _k(s, kind):
    return [c for c in s["calls"] if len(c) > 1 and c[1] == kind]


def test_worker_off(env):
    env["set"]["xds_mode"] = "off"
    assert env["WK"].run_xds_short_once()["skipped"] == "off" and not env["calls"]


def test_worker_opens_once_and_alerts_loud_only(env):
    env["sig"] = {"xdsA": _sig(), "xdsB": _sig()}
    env["drop"] = {"YUSDT"}
    r = env["WK"].run_xds_short_once()
    rs = env["rows"]()
    assert r["universe"] == 2 and r["opened"] == 4 and {x[1] for x in rs} == {"XUSDT", "BTCUSDT"}
    x = [z for z in rs if z[1] == "XUSDT" and z[0] == "xdsA"][0]
    assert x[2] == "OPEN" and x[3] == 1.6 and x[4] == T0 + H4 and x[7] == 2.2 and x[8] == 0.1
    assert len(env["tg"]) == 1 and env["tg"][0][1].count("🔴") == 2 and "B 확인형" not in env["tg"][0][1]
    assert env["WK"].run_xds_short_once()["opened"] == 0 and len(env["rows"]()) == 4     # :53 따라잡기 — 다시 안 엶
    assert "xds:last" in env["redis"]


def test_worker_skips_when_size_fails(env):
    env["sig"] = {"xdsA": _sig(stop=1.0)}                                     # 손절이 진입가 아래 → 수량 불가
    r = env["WK"].run_xds_short_once()
    assert r["opened"] == 0 and r["no_size"] >= 1 and not env["rows"]()


def test_worker_skips_when_signal_bar_not_latest(env):
    env["sig"] = {"xdsA": _sig()}
    for sym in ("XUSDT", "YUSDT", "BTCUSDT"):
        env["k"][(sym, "4h")] = env["k"][(sym, "4h")][:-1]
    assert env["WK"].run_xds_short_once()["opened"] == 0


def test_worker_closes_open_rows(env):
    from app.workers.pump_flip_worker import _dt
    ts = T0 - 10 * H1
    with env["Session"](env["eng"]) as db:
        db.add(env["Row"](mode="xdsC", symbol="ZUSDT", side="SHORT", signal_ts=ts - H4, entry_ts=ts, entry_price=Decimal("10"), sl_price=Decimal("10.5"),
                          tp_price=Decimal("9.5"), hi7=Decimal("0.2"), status="OPEN", opened_at=_dt(ts)))
        db.commit()
    env["k"][("ZUSDT", "1h")] = [{"t": ts + i * H1, "o": 10, "h": 10.1, "l": 9.9, "c": 10, "v": 1} for i in range(3)] + \
                                [{"t": ts + 3 * H1, "o": 10, "h": 10.7, "l": 9.9, "c": 10.6, "v": 1}]
    r = env["WK"].run_xds_short_once()
    z = env["rows"]()[0]
    assert r["closed"] == 1 and z[2] == "CLOSED" and z[5] == "손절" and z[6] < 0
    assert "🏁 C 추세 확인형 ZUSDT 손절" in env["tg"][0][1]


def test_worker_ban_mid(env, monkeypatch):
    env["sig"] = {"xdsA": _sig()}
    seq = iter([0, 0, 0, 5])
    import app.integrations.binance.client as BCm
    monkeypatch.setattr(BCm, "get_ip_ban_remaining_sec", lambda: next(seq, 5))
    assert env["WK"].run_xds_short_once()["skipped"] in ("ip_ban_mid", "ip_ban")


def test_worker_no_order_imports():
    import ast, pathlib
    root = pathlib.Path(__file__).resolve().parents[1] / "app"
    for f in ("workers/xds_short_worker.py", "services/xds/shadow.py"):
        mods = {n.module for n in ast.walk(ast.parse((root / f).read_text(encoding="utf-8"))) if isinstance(n, ast.ImportFrom)}
        assert not any(m and any(k in m for k in ("execution", "strategy_instance", "exchange_account", "surge_ladder", "crypto", "order")) for m in mods)


def test_scheduler_and_weight_registered():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1] / "app"
    src = (root / "workers/scheduler_runner.py").read_text(encoding="utf-8")
    assert 'guarded_job("xds_short"' in src and 'minute="23,53"' in src
    from app.integrations.binance import weight_priority as WP
    assert "xds_short" in WP.LOW_PRIORITY_CALLERS                 # 주문 없는 잡 → 낮은 우선순위 예산


def test_worker_one_symbol_error_does_not_block_others(env, monkeypatch):
    """한 종목의 판정·기록 오류 → 그 종목만 건너뛰고 다음 종목·알림은 계속."""
    env["sig"] = {"xdsA": _sig()}
    real = env["WK"].XS.entry_check
    calls = {"n": 0}

    def flaky(mode, px, stop):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("boom")
        return real(mode, px, stop)
    monkeypatch.setattr(env["WK"].XS, "entry_check", flaky)
    r = env["WK"].run_xds_short_once()
    assert r["failed"] == 1 and r["opened"] == 2 and r["skipped"] is None and len(env["tg"]) == 1


def test_worker_fetches_window_plus_live_bar(env, monkeypatch):
    """마감 300개 + 진행 중 1개를 받고, 판정엔 마감 300개만."""
    seen = []
    monkeypatch.setattr(env["WK"].XS, "last_bar_signals", lambda bars, btc: seen.append(len(bars)) or {})
    for sym in ("XUSDT", "YUSDT", "BTCUSDT"):
        env["k"][(sym, "4h")] = [{"t": T0 + H4 - (400 - i) * H4, "o": 2.0, "h": 2.1, "l": 1.9, "c": 2.0, "v": 1} for i in range(401)]
    env["WK"].run_xds_short_once()
    assert env["WK"].LIMIT_4H == 301 and seen and set(seen) == {300}


def test_worker_replay_error_isolated(env, monkeypatch):
    """열린 행 하나의 재생 오류 → 그 행만 건너뛰고 다른 행 닫기·새 진입은 계속."""
    from app.workers.pump_flip_worker import _dt
    ts = T0 - 10 * H1
    with env["Session"](env["eng"]) as db:
        for sym in ("PUSDT", "ZUSDT"):
            db.add(env["Row"](mode="xdsC", symbol=sym, side="SHORT", signal_ts=ts - H4, entry_ts=ts, entry_price=Decimal("10"), sl_price=Decimal("10.5"),
                              tp_price=Decimal("9.5"), hi7=Decimal("0.2"), status="OPEN", opened_at=_dt(ts)))
        db.commit()
    for sym in ("PUSDT", "ZUSDT"):
        env["k"][(sym, "1h")] = [{"t": ts + i * H1, "o": 10, "h": 10.7 if i == 3 else 10.1, "l": 9.9, "c": 10, "v": 1} for i in range(4)]
    real = env["WK"].XS.replay
    monkeypatch.setattr(env["WK"].XS, "replay", lambda arm, t, sl, atr, hrs: (_ for _ in ()).throw(ZeroDivisionError()) if hrs and env["calls"][-1][0] == "PUSDT" else real(arm, t, sl, atr, hrs))
    env["sig"] = {"xdsA": _sig()}
    r = env["WK"].run_xds_short_once()
    st = {z[1]: z[2] for z in env["rows"]()}
    assert r["closed"] == 1 and st["PUSDT"] == "OPEN" and st["ZUSDT"] == "CLOSED" and r["opened"] >= 1


def test_runtime_imports_without_numpy():
    """운영 이미지엔 numpy 가 없다(2026-12-15 배포에서 ModuleNotFoundError) — 워커·xds 패키지는 numpy 없이 읽혀야 한다."""
    import pathlib, subprocess, sys
    code = ("import sys; sys.modules['numpy'] = None\n"
            "from app.services.xds import shadow, engine, scoring, indicators, risk, config, paper\n"
            "from app.workers import xds_short_worker\n"
            "b = [{'t': i * 14400000, 'o': 1.0, 'h': 1.01, 'l': 0.99, 'c': 1.0, 'v': 1e6} for i in range(150)]\n"
            "print(shadow.last_bar_signals(b, {}))")
    r = subprocess.run([sys.executable, "-c", code], cwd=pathlib.Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-800:]
    assert r.stdout.strip() == "{}"
