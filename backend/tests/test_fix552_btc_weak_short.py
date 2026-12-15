"""Fix 552 비트코인 OBV·MACD 약세 SHORT 그림자 — 판정 순수 함수 + 워커(주문 없음).

연구 함수와의 일치는 로컬 실자료로 따로 쟀다(80종목 571,980 봉×갈래 불일치 0 · BTC 국면 672일 0 · 청산 재생 2,087건 0).
"""
from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given, settings, strategies as st

from app.services import btc_weak_short as B

H, H4, DAY = B.H, B.H4, B.DAY
P = B.Params()
T0 = 20802 * DAY                     # UTC 자정
NOW = T0 + H4 + 19 * 60_000          # 04:19 UTC


# ── 설정 ──
def test_params_defaults_and_bad_values():
    assert B.Params.from_raw(None) == P and B.Params.from_raw("{깨짐") == P and B.Params.from_raw("[1,2]") == P
    q = B.Params.from_raw('{"sl": 0.2, "tp": 5, "near": "x", "lo_min": 50, "lo_max": 40, "pump": true}')
    assert q.sl == 0.2 and q.tp == P.tp and q.near == P.near and (q.lo_min, q.lo_max) == (P.lo_min, P.lo_max) and q.pump == P.pump


# ── 비트코인 국면 ──
def _daily(closes, vols=None):
    return [{"t": i * DAY, "c": c, "v": (vols or [1.0] * len(closes))[i]} for i, c in enumerate(closes)]


def test_regime():
    up = [100 + i for i in range(80)] + [180 + 3 * i for i in range(10)]
    down = [200 - i for i in range(80)] + [120 - 3 * i for i in range(10)]
    assert B.btc_regime(_daily(up)) == B.STRONG and B.btc_regime(_daily(down)) == B.WEAK
    assert B.btc_regime(_daily(down[:59])) == B.MIXED


# ── 코인 조건 ──
def _geom(n_after_low=18, near=1.05, low=1.5):
    """0~119 평평(1.0) → 120~179 3.0 까지 오름 → 고점 뒤 내려가 저점 low → 그 뒤 n_after_low 봉 동안 저점 위 near 배에 머묾."""
    bars, px = [], []
    px += [1.0] * 120
    px += [1.0 + 2.0 * (i + 1) / 60 for i in range(60)]
    k = 300 - 180 - n_after_low - 1
    px += [3.0 - (3.0 - low * 1.04) * (i + 1) / k for i in range(k)]
    out = []
    for i, c in enumerate(px):
        out.append({"t": i * H4, "o": c, "h": c * 1.01, "l": c * 0.99, "c": c, "v": 1.0})
    out.append({"t": len(out) * H4, "o": low * 1.04, "h": low * 1.05, "l": low, "c": low * 1.04, "v": 1.0})
    for i in range(n_after_low):
        c = low * near
        out.append({"t": len(out) * H4, "o": c, "h": c * 1.005, "l": c * 0.995, "c": c, "v": 1.0})
    return out


def _cond_last(bars, ob_low=True, hist_neg=True):
    n = len(bars)
    ob, oma, hist = [0.0] * n, [1.0 if ob_low else -1.0] * n, [-1.0 if hist_neg else 1.0] * n
    return B._cond(bars, n - 1, P, ob, oma, hist)


def test_cond_geometry_and_weak_flags():
    g = _geom(18)
    assert _cond_last(g) == {"bwk1": True, "bwk0": True}
    assert _cond_last(g, ob_low=False) == {"bwk1": False, "bwk0": True}
    assert _cond_last(g, hist_neg=False) == {"bwk1": False, "bwk0": True}
    assert _cond_last(_geom(17)) == {"bwk1": False, "bwk0": False}          # 저점 뒤 17봉 = 3일 안 됨
    assert _cond_last(_geom(43)) == {"bwk1": False, "bwk0": False}          # 7일 넘음
    assert _cond_last(_geom(18, near=1.12)) == {"bwk1": False, "bwk0": False}   # 저점 +10% 밖
    assert B._cond(g, 178, P, [0.0] * len(g), [1.0] * len(g), [-1.0] * len(g)) == {"bwk1": False, "bwk0": False}   # 창 모자람


def test_cond_requires_pump_and_drop():
    flat = [{"t": i * H4, "o": 1.0, "h": 1.01, "l": 0.99, "c": 1.0, "v": 1.0} for i in range(300)]
    assert _cond_last(flat) == {"bwk1": False, "bwk0": False}


def test_coin_fire_edge_only():
    """저점 뒤 18봉째(막 켜짐)만 신호 · 19봉째는 앞 봉도 켜져 있어 신호 아님."""
    assert B.coin_fire(_geom(18), P)["bwk0"] is True
    assert B.coin_fire(_geom(19), P)["bwk0"] is False
    assert B.coin_fire(_geom(18)[:180], P) == {"bwk1": False, "bwk0": False}


# ── 청산 재생 ──
def hb(i, o, h, l, c):
    return {"t": i * H, "o": o, "h": h, "l": l, "c": c}


def rp(e, hrs, now, **k):
    return B.replay(e, e * 1.3, e * 0.7, hrs, now, **k)


def test_replay_stop_first_and_gap():
    z = rp(100, [hb(0, 100, 131, 69, 100)], NOW)                  # 같은 봉에 둘 다 → 손절
    assert z["why"] == "손절" and z["px"] == pytest.approx(130) and z["roi"] == pytest.approx(-30.2)
    z = rp(100, [hb(0, 100, 101, 99, 100), hb(1, 140, 150, 139, 145)], NOW)   # 손절가 위 갭 → 시가
    assert z["px"] == 140 and z["t"] == 2 * H and z["roi"] == pytest.approx(-40.2)


def test_replay_take_time_open_stale():
    z = rp(100, [hb(0, 100, 101, 99, 100), hb(1, 90, 91, 69, 70)], NOW)
    assert z["why"] == "익절" and z["roi"] == pytest.approx(29.8)
    hrs = [hb(i, 100, 101, 99, 95) for i in range(720)]
    z = rp(100, hrs + [hb(720, 50, 50, 10, 10)], 10 ** 15)
    assert z["why"] == "기한" and z["roi"] == pytest.approx(4.8) and z["t"] == 720 * H
    assert rp(100, hrs[:100], 100 * H + 3600) is None
    z = rp(100, hrs[:100], 100 * H + 73 * H)
    assert z["why"] == "자료끊김" and z["px"] == 95
    assert B.replay(0, 1, 1, hrs, NOW) is None
    assert B.replay(100, 120, 90, [hb(0, 100, 121, 99, 100)], NOW)["roi"] == pytest.approx(-20.2)   # 행에 저장된 가격을 쓴다


_bar = st.tuples(st.floats(50, 150), st.floats(0, 60), st.floats(0, 60), st.floats(0, 1))


@settings(max_examples=300, deadline=None)
@given(st.lists(_bar, min_size=1, max_size=800), st.lists(_bar, max_size=20))
def test_replay_props(raw, extra):
    """불변식: ① 손절 손익 ≤ −(손절폭+비용) ② 익절 손익 = 익절폭−비용 ③ 닫혔으면 30일 뒤 봉을 더해도 결과 같음 ④ 30일 다 차면 반드시 닫힘."""
    def mk(r, base):
        out = []
        for i, (o, up, dn, f) in enumerate(r):
            h, l = o + up, max(0.01, o - dn)
            out.append(hb(base + i, o, h, l, l + (h - l) * f))
        return out
    hrs = mk(raw, 0)
    z = rp(100, hrs, 10 ** 15, stale_h=10 ** 9)
    if len(hrs) >= 720:
        assert z is not None
    if z is None:
        return
    if z["why"] == "손절":
        assert z["roi"] <= -100 * (0.3 + B.COST) + 1e-9
    elif z["why"] == "익절":
        assert z["roi"] == pytest.approx(100 * (0.3 - B.COST))
    assert rp(100, hrs + mk(extra, len(hrs)), 10 ** 15, stale_h=10 ** 9) == z           # 닫힌 뒤 봉을 덧붙여도(조기 청산 포함) 같음
    if len(hrs) >= 720:
        assert rp(100, hrs[:720] + mk(extra, 720), 10 ** 15, stale_h=10 ** 9) == z     # 30일 뒤 봉은 아무 영향 없음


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
    from app.workers import btc_weak_short_worker as WK
    from app.workers import pump_flip_worker as W

    @compiles(BigInteger, "sqlite")
    def _bi(t, c, **kw):   # noqa: ANN001
        return "INTEGER"
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Row.__table__.create(eng)
    s = {"set": {}, "k": {}, "ban": 0, "calls": [], "tg": [], "redis": {}, "regime": B.WEAK, "fire": {}, "drop": set(), "tick": ["XUSDT", "YUSDT", "BTCUSDT", "ABCBUSD"]}
    monkeypatch.setattr(WK, "SessionLocal", lambda: Session(eng))
    monkeypatch.setattr(WK, "PACE_S", 0)
    monkeypatch.setattr(W, "_setting", lambda db, k, d: s["set"].get(k, d))
    monkeypatch.setattr(W, "_now_ms", lambda: NOW)
    monkeypatch.setattr(BCm, "get_ip_ban_remaining_sec", lambda: s["ban"])
    monkeypatch.setattr(PL, "non_coin_symbols", lambda db, syms: {x for x in syms if x in s["drop"]})
    monkeypatch.setattr(B, "btc_regime", lambda d: s["regime"])
    monkeypatch.setattr(B, "coin_fire", lambda bars, p: {m: s["fire"].get(m, False) for m in B.MODES})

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

        def set(self, k, v): s["redis"][k] = v

        def get(self, k): return s["redis"].get(k)
    monkeypatch.setattr("app.core.redis_client.get_redis_client", lambda: FR())
    monkeypatch.setattr(N, "NotificationService", lambda db: type("S", (), {"send_system_alert": lambda self, title, body: s["tg"].append((title, body))})())
    s["k"][("BTCUSDT", "1d")] = [{"t": T0 - (100 - i) * DAY, "o": 1, "h": 1, "l": 1, "c": 1, "v": 1} for i in range(101)]   # 마지막 = 오늘(진행 중)
    for sym in ("XUSDT", "YUSDT", "BTCUSDT"):
        s["k"][(sym, "4h")] = [{"t": T0 + H4 - (200 - i) * H4, "o": 2.0, "h": 2.1, "l": 1.9, "c": 2.0, "v": 1} for i in range(201)]   # 마지막 = 04:00 진행 중
    s["k"][("XUSDT", "4h")][-1]["o"] = 1.6

    def rows():
        with Session(eng) as db:
            return [(r.mode, r.symbol, r.status, float(r.entry_price), int(r.entry_ts), r.exit_reason, None if r.roi_pct is None else float(r.roi_pct))
                    for r in db.query(Row).order_by(Row.id)]
    s["rows"], s["Row"], s["Session"], s["eng"], s["WK"] = rows, Row, Session, eng, WK
    return s


def _k(s, kind):
    return [c for c in s["calls"] if len(c) > 1 and c[1] == kind]


def test_worker_off(env):
    env["set"]["btcweak_mode"] = "off"
    assert env["WK"].run_btc_weak_short_once()["skipped"] == "off" and not env["calls"]


def test_worker_not_weak_no_scan(env):
    env["regime"] = B.MIXED
    r = env["WK"].run_btc_weak_short_once()
    assert r["regime"] == B.MIXED and not _k(env, "4h") and ("ticker",) not in env["calls"] and not env["rows"]()


def test_worker_stale_daily_no_scan(env):
    env["k"][("BTCUSDT", "1d")] = env["k"][("BTCUSDT", "1d")][:-2]          # 어제 일봉 없음
    r = env["WK"].run_btc_weak_short_once()
    assert r["regime"] is None and not _k(env, "4h")


def test_worker_weak_opens_once(env):
    env["fire"] = {"bwk1": True, "bwk0": True}
    env["drop"] = {"YUSDT"}
    r = env["WK"].run_btc_weak_short_once()
    rs = env["rows"]()
    assert r["universe"] == 2 and r["opened"] == 4 and {x[1] for x in rs} == {"XUSDT", "BTCUSDT"}   # 주식형·BUSD 제외
    x = [z for z in rs if z[1] == "XUSDT" and z[0] == "bwk1"][0]
    assert x[2] == "OPEN" and x[3] == 1.6 and x[4] == T0 + H4
    assert len(env["tg"]) == 1 and "XUSDT 1.6" in env["tg"][0][1] and env["tg"][0][1].count("🔴") == 2   # 알림은 bwk1 만
    r2 = env["WK"].run_btc_weak_short_once()                                  # :49 따라잡기 — 같은 자리 다시 안 엶
    assert r2["opened"] == 0 and len(env["rows"]()) == 4


def test_worker_skips_when_signal_bar_not_latest(env):
    env["fire"] = {"bwk1": True}
    for sym in ("XUSDT", "YUSDT", "BTCUSDT"):
        env["k"][(sym, "4h")] = env["k"][(sym, "4h")][:-1]                   # 진행 중 봉 없음 → 진입가 모름
    assert env["WK"].run_btc_weak_short_once()["opened"] == 0


def test_worker_closes_open_rows(env):
    from app.workers.pump_flip_worker import _dt
    Row, Session = env["Row"], env["Session"]
    ts = T0 - 10 * H
    with Session(env["eng"]) as db:
        db.add(Row(mode="bwk1", symbol="ZUSDT", side="SHORT", signal_ts=ts - H4, entry_ts=ts, entry_price=Decimal("10"), sl_price=Decimal("13"),
                   tp_price=Decimal("7"), status="OPEN", opened_at=_dt(ts)))
        db.commit()
    env["k"][("ZUSDT", "1h")] = [{"t": ts + i * H, "o": 10, "h": 10.5, "l": 9.5, "c": 10, "v": 1} for i in range(5)] + \
                                [{"t": ts + 5 * H, "o": 10, "h": 10.2, "l": 6.5, "c": 6.8, "v": 1}]
    env["regime"] = B.MIXED
    r = env["WK"].run_btc_weak_short_once()
    z = env["rows"]()[0]
    assert r["closed"] == 1 and z[2] == "CLOSED" and z[5] == "익절" and z[6] == pytest.approx(29.8)
    assert "🏁 SHORT ZUSDT 익절 +29.8%" in env["tg"][0][1]


def test_worker_ban_mid(env, monkeypatch):
    env["fire"] = {"bwk1": True}
    seq = iter([0, 0, 0, 0, 5])
    import app.integrations.binance.client as BCm
    monkeypatch.setattr(BCm, "get_ip_ban_remaining_sec", lambda: next(seq, 5))
    r = env["WK"].run_btc_weak_short_once()
    assert r["skipped"] in ("ip_ban_mid", "ip_ban")


def test_worker_no_order_imports():
    import ast, pathlib
    src = pathlib.Path(__file__).resolve().parents[1] / "app/workers/btc_weak_short_worker.py"
    mods = {n.module for n in ast.walk(ast.parse(src.read_text(encoding="utf-8"))) if isinstance(n, ast.ImportFrom)}
    assert not any(m and any(k in m for k in ("execution", "strategy_instance", "exchange_account", "surge_ladder", "crypto", "order")) for m in mods)


def _open_row(env, sym, ts, e=10.0, sl=13.0, tp=7.0, mode="bwk1"):
    from app.workers.pump_flip_worker import _dt
    with env["Session"](env["eng"]) as db:
        db.add(env["Row"](mode=mode, symbol=sym, side="SHORT", signal_ts=ts - H4, entry_ts=ts, entry_price=Decimal(str(e)), sl_price=Decimal(str(sl)),
                          tp_price=Decimal(str(tp)), status="OPEN", opened_at=_dt(ts)))
        db.commit()


def test_worker_long_open_row_closes_by_time_not_stale(env):
    """30일 넘게 지난 행 — 720번째 봉에서 「기한」(1,000봉 한 번으로 충분 · 마지막 받은 봉을 최신으로 착각해 「자료끊김」 아님)."""
    ts = NOW - NOW % H - 1100 * H
    env["k"][("QUSDT", "1h")] = [{"t": ts + i * H, "o": 10, "h": 10.5, "l": 9.5, "c": 9 + (i == 719), "v": 1} for i in range(1099)]
    _open_row(env, "QUSDT", ts)
    env["regime"] = B.MIXED
    env["WK"].run_btc_weak_short_once()
    z = env["rows"]()[0]
    assert z[5] == "기한" and z[6] == pytest.approx(-0.2) and len(_k(env, "1h")) == 1


def test_hours_pages(env):
    """1,000봉 넘게 필요하면 나눠 받는다(보유 기간 상수를 늘려도 안전)."""
    ts = 0
    env["k"][("PUSDT", "1h")] = [{"t": i * H, "o": 1, "h": 1, "l": 1, "c": 1, "v": 1} for i in range(1500)]
    calls = []

    def fetch(sym, iv, lim, start):
        calls.append(start)
        b = [x for x in env["k"][(sym, iv)] if x["t"] >= start][:lim]
        return [[x["t"], *(str(x[q]) for q in "ohlcv"), 0] for x in b]
    import app.workers.btc_weak_short_worker as WK
    old = B.DAYS
    try:
        B.DAYS = 60
        out = WK._hours(fetch, "PUSDT", ts, 1500 * H)
    finally:
        B.DAYS = old
    assert len(out) == 1440 and calls == [0, 1000 * H] and WK._contig(out, H)


def test_worker_open_row_keeps_entry_terms(env):
    """진입 뒤 btcweak_params 의 손절 폭을 바꿔도 열린 행은 저장된 손절가로."""
    ts = T0 - 10 * H
    _open_row(env, "VUSDT", ts)
    env["set"]["btcweak_params"] = '{"sl": 0.2}'
    env["k"][("VUSDT", "1h")] = [{"t": ts + i * H, "o": 10, "h": 12.5, "l": 9.5, "c": 10, "v": 1} for i in range(8)]
    env["regime"] = B.MIXED
    env["WK"].run_btc_weak_short_once()
    assert env["rows"]()[0][2] == "OPEN"


def test_worker_ban_after_close_still_alerts(env, monkeypatch):
    ts = T0 - 10 * H
    _open_row(env, "AUSDT", ts)
    _open_row(env, "BUSDT", ts)
    env["k"][("AUSDT", "1h")] = [{"t": ts + i * H, "o": 10, "h": 14, "l": 9.5, "c": 13, "v": 1} for i in range(3)]
    import app.integrations.binance.client as BCm
    seq = iter([0, 0, 5])
    monkeypatch.setattr(BCm, "get_ip_ban_remaining_sec", lambda: next(seq, 5))
    r = env["WK"].run_btc_weak_short_once()
    assert r["skipped"] == "ip_ban_mid" and "AUSDT 손절" in env["tg"][0][1]


def test_worker_flip_to_weak_alerts_once(env):
    """Fix 554 — 엇갈림 → 약세가 된 첫 실행에만 📉 알림, 같은 날 :49·다음 실행엔 다시 안 보냄, 약세가 풀렸다 다시 오면 또 알림."""
    env["regime"] = B.MIXED
    env["WK"].run_btc_weak_short_once()
    assert not env["tg"]                                                      # 엇갈림 = 알림 없음
    env["regime"] = B.WEAK
    r = env["WK"].run_btc_weak_short_once()
    assert r["flip"] and len(env["tg"]) == 1 and env["tg"][0][1].startswith("📉")
    r = env["WK"].run_btc_weak_short_once()
    assert not r["flip"] and len(env["tg"]) == 1                              # 신호 없으면 메시지도 없음
    env["regime"] = B.STRONG
    env["WK"].run_btc_weak_short_once()
    env["regime"] = B.WEAK
    assert env["WK"].run_btc_weak_short_once()["flip"] and len(env["tg"]) == 2


def test_worker_flip_first_run_and_unknown(env):
    """지난 국면 기록이 없거나 깨졌으면 약세일 때 알림 · 오늘 국면을 모르면(None) 기록을 건드리지 않는다."""
    env["redis"]["btcweak:regime"] = "깨진값"
    assert env["WK"].run_btc_weak_short_once()["flip"]
    env["redis"]["btcweak:regime"] = '{"g": true}'
    assert env["WK"].run_btc_weak_short_once()["flip"]                        # bool 은 국면 아님
    before = env["redis"]["btcweak:regime"]
    env["k"][("BTCUSDT", "1d")] = env["k"][("BTCUSDT", "1d")][:-2]
    assert env["WK"].run_btc_weak_short_once()["regime"] is None and env["redis"]["btcweak:regime"] == before


def test_worker_flip_retries_when_send_fails(env, monkeypatch):
    """바뀜 알림 전송이 실패하면 기록을 남기지 않아 다음 실행에 다시 보낸다 · 텔레그램 끔이면 기록만."""
    import app.services.notification_service as N

    def boom(db):
        raise RuntimeError("tg down")
    monkeypatch.setattr(N, "NotificationService", boom)
    env["regime"] = B.WEAK
    assert env["WK"].run_btc_weak_short_once()["flip"] and "btcweak:regime" not in env["redis"]
    env["set"]["btcweak_telegram"] = "0"
    env["WK"].run_btc_weak_short_once()
    assert '"g": -1' in env["redis"]["btcweak:regime"]
