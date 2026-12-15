"""Fix 543 — 급등 정점 SHORT 「내려온 것을 확인하고 진입」 그림자 (순수 함수 + 워커)."""
from __future__ import annotations

import ast
import importlib.util
import pathlib
import random
import sys
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.services import pump_flip_confirm as C
from app.workers import pump_flip_confirm_worker as CW
from app.workers import pump_flip_worker as W

H1 = C.H1
T0 = 1_796_400_000_000 // W.H4 * W.H4


def bar(i, o, h, l, c, done=True):
    return {"t": T0 + i * H1, "o": o, "h": h, "l": l, "c": c, "v": 1000.0 + i % 7, "done": done}


# ---------- 진입 자리 ----------
def test_entry_is_next_open_after_first_close_below():
    rows = [bar(0, 100, 101, 96, 98), bar(1, 98, 99, 95, 97), bar(2, 96.8, 99, 90, 91), bar(3, 91, 92, 88, 89)]
    assert C.find_entry(100, T0, rows, 0.03, 120) == (T0 + 2 * H1, 96.8)       # 정확히 −3% 종가 포함 · 다음 봉 시가
    assert C.find_entry(100, T0, rows, 0.10, 120) is None                       # 마지막 봉에서 확인 → 다음 봉이 아직 없다
    assert C.find_entry(100, T0, rows + [bar(4, 88.5, 89, 88, 88, done=False)], 0.10, 120) == (T0 + 4 * H1, 88.5)   # 진행 중 봉의 시가는 확정값
    assert C.find_entry(100, T0, [], 0.0, 120) == (T0, 100)


def test_wick_or_running_bar_does_not_confirm():
    assert C.find_entry(100, T0, [bar(0, 100, 101, 80, 99), bar(1, 99, 99, 80, 85, done=False)], 0.03, 120) is None


def test_expired_gap_and_break():
    flat = [bar(i, 100, 101, 99, 100) for i in range(13)]
    assert C.find_entry(100, T0, flat, 0.03, 12) == "expired"
    assert C.find_entry(100, T0, flat[:12], 0.03, 12) == "expired"               # 창이 다 마감되면 다음 봉을 기다리지 않는다
    assert C.find_entry(100, T0, flat[:11] + [bar(11, 100, 100, 95, 96)], 0.03, 12) is None
    last = flat[:11] + [bar(11, 100, 100, 95, 96), bar(12, 96, 96, 95, 95)]
    assert C.find_entry(100, T0, last, 0.03, 12) == (T0 + 12 * H1, 96)          # 창의 마지막 봉에서 확인
    assert C.find_entry(100, T0, flat[:2] + [bar(3, 100, 100, 90, 90), bar(4, 90, 90, 90, 90)], 0.03, 120) is None   # 빠진 봉
    assert C.find_entry(100, T0, [bar(0, 100, 101, 99, 100), bar(1, 12.5, 13, 12, 12.5)], 0.03, 120) == "void"       # 8:1 계약 변경


# ---------- 청산 ----------
def test_replay_hand_numbers():
    z = C.replay(100, 125, T0, [bar(0, 100, 126, 99, 110)])
    assert (z["status"], z["why"], z["exit_px"]) == ("CLOSED", "손절", 125) and z["roi"] == pytest.approx(-50 - 0.2 - 0.25)
    z = C.replay(100, 125, T0, [bar(0, 100, 101, 87, 87.2), bar(1, 87.2, 90.5, 87, 90)])
    # TP1(−12.5%)에서 25% 정리 · 고점 ROI 26 → 21 자리(89.5)에서 잔량 75%
    assert z["why"] == "추적" and z["exit_px"] == pytest.approx(89.5) and z["tp_n"] == 1
    assert z["roi"] == pytest.approx(-0.2 + 0.25 * (25 - 0.2 * 0.875) + 0.75 * (21 - 0.2 * 0.895))
    assert C.replay(100, 125, T0, [bar(0, 100, 130, 80, 85)])["why"] == "손절"    # 같은 봉이면 손절 먼저
    assert C.replay(100, 125, T0, [bar(0, 100, 101, 99, 100), bar(1, 800, 810, 790, 800)])["why"] == "무효"
    assert C.replay(100, 125, T0, [bar(0, 100, 130, 99, 100, done=False)])["status"] == "OPEN"


def _walk(seed, n=400, vol=0.03):
    r, px, out = random.Random(seed), 100.0, []
    for i in range(n):
        o = px; c = o * (1 + r.gauss(0, vol)); out.append(bar(i, o, max(o, c) * (1 + abs(r.gauss(0, vol / 2))), min(o, c) * (1 - abs(r.gauss(0, vol / 2))), c)); px = c
    return out


def test_replay_matches_research_engine():
    """연구 재생(채택 근거)과 같은 값 — 식이 갈라지면 비교가 무의미하다."""
    d = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "entry_condition_study"
    if not (d / "pump_tp_variants_study_2026_12_09.py").exists():
        pytest.skip("연구 파일 없음")
    sys.path.insert(0, str(d))
    try:
        spec = importlib.util.spec_from_file_location("_rescue543", d / "pump_stop_rescue_study_2026_12_13.py")
        S = importlib.util.module_from_spec(spec); spec.loader.exec_module(S)
    finally:
        sys.path.remove(str(d))
    closed = 0
    for seed in range(150):
        rows = _walk(seed); raw = [[x["t"], x["o"], x["h"], x["l"], x["c"], 1.0] for x in rows]
        a, z = S.sim(raw, 0, {"side": "SHORT", "e": 100.0, "sl": 125.0}, "now"), C.replay(100, 125, T0, rows)
        if a["why"] == "OPEN":
            assert z["status"] == "OPEN"
            continue
        closed += 1
        assert z["roi"] == pytest.approx(a["pnl"] / 10, abs=1e-6) and z["closed_ts"] == a["out"], seed
    assert closed > 100


def test_no_lookahead_and_split_replay():
    for seed in range(60):
        rows = _walk(seed, 200); z = C.replay(100, 125, T0, rows)
        e = C.find_entry(100, T0, rows, 0.03, 120)
        if z["status"] == "CLOSED":
            cut = next(i for i, x in enumerate(rows) if x["t"] + H1 == z["closed_ts"]) + 1
            assert C.replay(100, 125, T0, rows[:cut] + _walk(seed + 999, 200)[cut:]) == z
            assert C.replay(100, 125, T0, rows[:cut - 1])["status"] == "OPEN"
        if isinstance(e, tuple):
            i = (e[0] - T0) // H1
            assert C.find_entry(100, T0, rows[:i + 1], 0.03, 120) == e and C.find_entry(100, T0, rows[:i], 0.03, 120) is None
            assert rows[i - 1]["c"] <= 97 * (1 + 1e-9) and all(x["c"] > 97 for x in rows[:i - 1])


def test_params_bounds():
    assert C.Params.from_raw(None) == C.Params(120, 0.25) and C.Params.from_raw('{"wait_h": 48, "sl": 0.2}') == C.Params(48, 0.2)
    assert C.Params.from_raw('{"ind_tp": 0.1, "ind_sl": 0.9}') == C.Params(ind_tp=0.1)
    for bad in ("{x", "[1]", '{"wait_h": 5, "sl": 0.9}', '{"wait_h": "a", "sl": NaN}', '{"wait_h": true}'):
        assert C.Params.from_raw(bad) == C.Params()


# ---------- 워커 ----------
@pytest.fixture()
def env(monkeypatch):
    from sqlalchemy import BigInteger, create_engine
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import Session
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    import app.integrations.binance.client as B

    @compiles(BigInteger, "sqlite")
    def _bi(t, c, **kw):   # noqa: ANN001
        return "INTEGER"
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Row.__table__.create(eng)
    st = {"now": T0 + 3 * H1, "set": {}, "k": {}, "ban": 0, "calls": 0, "tg": [], "bad": set()}
    monkeypatch.setattr(CW, "SessionLocal", lambda: Session(eng))
    monkeypatch.setattr(W, "_setting", lambda db, k, d: st["set"].get(k, d))
    monkeypatch.setattr(W, "_now_ms", lambda: st["now"])
    monkeypatch.setattr(B, "get_ip_ban_remaining_sec", lambda: st["ban"])

    class BC:
        def __init__(self, **kw): assert not kw["api_key"]

        def get_klines(self, symbol, interval, limit, start_time=None):
            st["calls"] += 1
            if symbol in st["bad"]:
                raise RuntimeError("x")
            return [[x["t"], *(str(x[q]) for q in "ohlcv"), 0, str(x["v"])] for x in st["k"].get(symbol, []) if start_time <= x["t"] <= st["now"]][:limit]
    monkeypatch.setattr(B, "BinanceClient", BC)
    monkeypatch.setattr("app.core.redis_client.get_redis_client", lambda: type("R", (), {"setex": lambda *a: None})())
    import app.services.notification_service as N
    monkeypatch.setattr(N, "NotificationService", lambda db: type("S", (), {"send_system_alert": lambda self, title, body: st["tg"].append((title, body))})())

    def base(sym="XUSDT", mode="shadow", status="OPEN", side="SHORT"):
        with Session(eng) as db:
            db.add(Row(mode=mode, symbol=sym, side=side, signal_ts=T0 - W.H4, entry_ts=T0, entry_price=Decimal("100"), sl_price=Decimal("120"),
                       tp_price=Decimal("87.5"), status=status, opened_at=datetime.fromtimestamp(T0 / 1000, timezone.utc))); db.commit()

    def rows():
        with Session(eng) as db:
            return {(r.mode, r.symbol): r for r in db.query(Row).all()}
    st["base"], st["rows"] = base, rows
    return st


def test_worker_confirms_even_after_base_stopped(env):
    """핵심: 1차는 위로 손절됐어도 나중에 신호가 아래로 내려오면 들어간다 · 다시 돌려도 중복 없음."""
    env["base"](status="CLOSED")
    env["k"]["XUSDT"] = [bar(0, 100, 130, 99, 128), bar(1, 128, 129, 99, 101), bar(2, 101, 101, 95, 96), bar(3, 96, 97, 94, 95), bar(4, 95, 96, 80, 81), bar(5, 81, 90, 81, 89)]
    env["now"] = T0 + 3 * H1 + 1
    assert CW.run_pump_flip_confirm_once()["opened"] == 2
    r = env["rows"]()
    assert r["cfm4h00", "XUSDT"].exit_reason == "손절" and float(r["cfm4h00", "XUSDT"].roi_pct) == pytest.approx(-50.45)
    c = r["cfm4h03", "XUSDT"]
    assert (c.status, int(c.entry_ts), float(c.entry_price), int(c.signal_ts)) == ("OPEN", T0 + 3 * H1, 96.0, T0 - W.H4) and float(c.sl_price) == 120.0
    assert ("cfm4h10", "XUSDT") not in r and len(env["tg"]) == 1 and "3% 확인 진입" in env["tg"][0][1]
    assert CW.run_pump_flip_confirm_once()["opened"] == 0 and len(env["rows"]()) == 3 and len(env["tg"]) == 1
    env["set"]["pumpflip_confirm_params"] = '{"sl": 0.10}'                      # 설정이 바뀌어도 열린 행의 손절은 그대로
    env["now"] = T0 + 6 * H1 + 1
    s = CW.run_pump_flip_confirm_once()
    r = env["rows"]()
    assert s["closed"] == 2 and r["cfm4h10", "XUSDT"].exit_reason == "손절" and float(r["cfm4h10", "XUSDT"].sl_price) == pytest.approx(89.1)   # 새 행만 새 손절폭
    assert r["cfm4h03", "XUSDT"].exit_reason == "추적" and float(r["cfm4h03", "XUSDT"].sl_price) == 120.0
    assert r["cfm4h03", "XUSDT"].roi_pct > 0 and r["shadow", "XUSDT"].status == "CLOSED" and r["shadow", "XUSDT"].exit_price is None   # 1차 행 불변


def test_worker_families_sides_off_ban_and_isolation(env):
    env["base"]("AUSDT"); env["base"]("BUSDT", mode="shadow4x"); env["base"]("CUSDT", side="LONG"); env["base"]("DUSDT", mode="shadow1h")
    for s in "ABCD":
        env["k"][s + "USDT"] = [bar(i, 100, 101, 99, 100) for i in range(4)]
    env["set"]["pumpflip_confirm_mode"] = "off"
    assert CW.run_pump_flip_confirm_once()["skipped"] == "off" and env["calls"] == 0
    env["set"].clear(); env["ban"] = 60
    assert CW.run_pump_flip_confirm_once()["skipped"] == "ip_ban" and env["calls"] == 0
    env["ban"] = 0; env["bad"].add("AUSDT")
    s = CW.run_pump_flip_confirm_once()
    assert s["failed"] == 1 and {k for k in env["rows"]() if k[0].startswith("cfm")} == {("cfm4x00", "BUSDT")}
    env["bad"].clear()
    assert CW.run_pump_flip_confirm_once()["opened"] == 1 and not env["tg"]                # 「바로」 갈래는 알리지 않는다


def test_worker_catches_up_same_answer(env):
    """한 시간마다 돌린 것 = 멈췄다가 한 번에 돌린 것."""
    def run(hours):
        for h in hours:
            env["now"] = T0 + h * H1 + 780_000
            CW.run_pump_flip_confirm_once()
        return {k: (int(r.entry_ts), r.entry_price, r.status, r.exit_price, r.exit_reason, r.roi_pct) for k, r in env["rows"]().items() if k[0].startswith("cfm")}
    for i in range(8):
        env["base"](f"S{i}USDT"); env["base"](f"Z{i}USDT")
        env["k"][f"S{i}USDT"] = env["k"][f"Z{i}USDT"] = _walk(i, 160)
    hold = {k: env["k"].pop(k) for k in list(env["k"]) if k.startswith("Z")}
    a = run(range(1, 150)); env["k"].update(hold); a = run([150])
    for i in range(8):
        for arm in ("cfm4h00", "cfm4h03", "cfm4h10", "cfm4hi4", "cfm4hs6", "cfm4hn1"):
            x, y = a.get((arm, f"S{i}USDT")), a.get((arm, f"Z{i}USDT"))
            assert x == y, (arm, i, x, y)
    assert any(k[0] == "cfm4h03" and v[2] == "CLOSED" for k, v in a.items())


def test_no_order_code_and_registered():
    root = pathlib.Path(__file__).resolve().parents[1] / "app"
    for f in ("services/pump_flip_confirm.py", "workers/pump_flip_confirm_worker.py"):
        for n in ast.walk(ast.parse((root / f).read_text(encoding="utf-8"))):
            mods = [n.module or ""] + [a.name for a in n.names] if isinstance(n, ast.ImportFrom) else [a.name for a in n.names] if isinstance(n, ast.Import) else []
            assert not any(w in m for m in mods for w in ("pump_flip_live", "execution", "strategy_service", "strategy_instance", "copy_orders"))
    s = (root / "workers/scheduler_runner.py").read_text(encoding="utf-8")
    assert 'guarded_job("pump_flip_confirm"' in s
    assert all(len(f + a) <= 8 for f in CW.BASES.values() for a in C.ARMS)
    from app.api.v1.strategy_activity import NOTE_KEYS, SHADOW_MODES
    assert set(NOTE_KEYS) == set(SHADOW_MODES)


def test_verdict_rules():
    d = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "entry_condition_study" / "pump_confirm_verdict_2027_02_14.py"
    spec = importlib.util.spec_from_file_location("_v543", d); V = importlib.util.module_from_spec(spec); spec.loader.exec_module(V)
    good = [{"00": -50.0}] * 10 + [{"00": 30.0, "03": 20.0}] * 20
    r = V.verdict(good, "03")
    assert (r["확인"], r["바로"], r["차이"], r["진입"], r["판정"]) == (4000, 1000, 3000, 20, "통과")
    assert V.verdict(good[:20], "03")["판정"].startswith("표본 부족")
    assert V.verdict([{"00": 30.0, "03": 20.0}] * 30, "03")["판정"] == "채택 안 함"
    assert V.verdict(good, "i4")["판정"] != "통과"
    ind = [{"00": -50.0, "i4": 15.0}] * 22 + [{"00": -50.0, "i4": -80.0}] * 3
    assert V.verdict(ind, "i4")["승률"] == 88.0 and V.verdict(ind, "i4")["판정"] == "통과"
    from types import SimpleNamespace as NS
    t = int(V.SINCE.timestamp() * 1000)
    mk = lambda m, s, ts, roi, st="CLOSED", why="손절": NS(mode=m, symbol=s, signal_ts=ts, entry_ts=ts + 4 * H1, status=st, roi_pct=roi, exit_reason=why,   # noqa: E731
                                                        opened_at=datetime.fromtimestamp((ts + 4 * H1) / 1000, timezone.utc))
    full = lambda s, ts, last=("CLOSED", "미진입"), f="cfm4h": [mk(f + "00", s, ts, -50), *(mk(f + a, s, ts, None, why="미진입") for a in ("03", "10")), mk(f + "i4", s, ts, None, *last)]   # noqa: E731
    want = {"00": -50.0, "03": None, "10": None, "i4": None}
    assert V.collect(full("A", t) + full("A", t, f="cfm4x")) == [want]                 # 4H·완화 같은 신호는 한 번
    assert V.collect(full("B", t, ("OPEN", None))) == [] and V.collect(full("B", t)[:3]) == []    # 열림 · 못 본 갈래는 아직
    assert V.collect(full("E", t, ("OPEN", None)) + full("E", t, f="cfm4x")) == [want]  # 덜 끝난 4H 짝이 끝난 완화 짝을 밀어내지 않는다
    assert V.collect(full("C", t - 12 * H1)) == [] and V.collect(full("D", t, ("CLOSED", "무효"))) == []


def _research():
    d = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "entry_condition_study" / "pump_confirm_indicator_study_2026_12_14.py"
    src = d.read_text(encoding="utf-8")
    ns: dict = {"H": H1, "Q": None}
    exec(src[src.index("def ema("):src.index("CACHE = {}")], ns)                       # 지표 정의 부분만(자료 없이) 가져와 비교
    return ns


def test_indicators_match_research_and_no_lookahead():
    R = _research(); hit = 0
    for seed in range(25):
        rows = _walk(seed, 500, 0.02); raw = [[x["t"], x["o"], x["h"], x["l"], x["c"], x["v"]] for x in rows]
        f1 = R["ind"](raw); b4 = R["agg4"](raw); f4 = {b[0] + 4 * H1: z for b, z in zip(b4, R["ind"](b4))}
        ok = lambda z: z is not None and z[0] < 50 and z[1] < 0 and z[2] < 0 and z[3] < 0   # noqa: E731
        g = C.indicator_gate(rows)
        for i, x in enumerate(rows):
            want = ok(f1[i]) and ok(f4.get((x["t"] + H1) // (4 * H1) * 4 * H1))
            assert g[x["t"]] == want, (seed, i)
            hit += want
        cut = C.indicator_gate(rows[:300] + _walk(seed + 500, 500)[300:])
        assert all(cut[x["t"]] == g[x["t"]] for x in rows[:300])                        # 뒤 봉을 바꿔도 앞 판정 그대로
    assert hit > 100


def test_indicator_arm_single_exit_and_worker(env):
    z = C.replay(100, 140, T0, [bar(0, 100, 130, 95, 98), bar(1, 98, 99, 91, 95)], 92)
    assert (z["why"], z["exit_px"]) == ("익절", 92) and z["roi"] == pytest.approx(16 - 0.2 - 0.2 * 0.92)
    assert C.replay(100, 140, T0, [bar(0, 100, 141, 80, 98)], 92)["why"] == "손절"
    px, hist = 60.0, []
    for i in range(-400, 0):
        n = px * (1.004 if i < -60 else 0.998); hist.append(bar(i, px, max(px, n), min(px, n), n)); px = n
    k = 100 / px
    hist = [{**x, **{q: x[q] * k for q in "ohlc"}} for x in hist]; after, px = [], 100.0
    for i in range(0, 40):
        after.append(bar(i, px, px, px * 0.994, px * 0.994)); px *= 0.994
    env["base"](); env["k"]["XUSDT"] = hist + after; env["now"] = T0 + 35 * H1 + 1
    CW.run_pump_flip_confirm_once(); r = env["rows"]()["cfm4hi4", "XUSDT"]
    assert env["calls"] == 1 and int(r.entry_ts) == T0 + 6 * H1 and r.exit_reason == "익절"      # 0.994^6 = −3.5% 첫 확인은 6번째 봉 마감
    assert float(r.sl_price) == pytest.approx(float(r.entry_price) * 1.4) and float(r.tp_price) == pytest.approx(float(r.entry_price) * 0.92)
    assert any("지표 합의" in b for _, b in env["tg"])
    for arm, sl in (("cfm4hs6", 1.6), ("cfm4hn1", 1.9)):                                # 🪙 Fix 546: 같은 진입 · 1배 · 익절 12.5% · 알림은 i4 것만
        x = env["rows"]()[arm, "XUSDT"]; e = float(r.entry_price)
        assert (int(x.entry_ts), float(x.entry_price), x.exit_reason) == (int(r.entry_ts), e, "익절")
        assert float(x.sl_price) == pytest.approx(e * sl) and float(x.tp_price) == pytest.approx(e * 0.875) and float(x.roi_pct) == pytest.approx(12.5 - 0.1 - 0.0875, abs=1e-3)
    assert not any("1배" in b.split("\n")[0] for _, b in env["tg"])


def test_missed_rows_and_one_fetch_per_symbol(env):
    env["base"](); env["base"](mode="shadow4x"); env["k"]["XUSDT"] = [bar(i, 100, 101, 99, 100) for i in range(-400, 200)]
    env["now"] = T0 + 121 * H1
    s = CW.run_pump_flip_confirm_once(); r = env["rows"]()
    assert env["calls"] == 1 and s["missed"] == 24
    assert all(r[f + a, "XUSDT"].exit_reason == "미진입" and r[f + a, "XUSDT"].roi_pct is None and r[f + a, "XUSDT"].status == "CLOSED" for f in ("cfm4h", "cfm4x") for a in ("03", "10", "i4", "s6", "n1", "g1", "g2", "g3", "h2", "h3", "g4", "h4"))
    assert not env["tg"] and CW.run_pump_flip_confirm_once()["missed"] == 0


def test_stuck_old_row_does_not_hide_new_signal(env):
    """봉이 빠져 오래 열린 행이 있어도(1,500시간 넘게 전) 같은 종목의 새 신호를 본다."""
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    old = T0 - 2000 * H1
    with CW.SessionLocal() as db:
        for m in ("shadow", "cfm4h03"):
            db.add(Row(mode=m, symbol="XUSDT", side="SHORT", signal_ts=old - W.H4, entry_ts=old, entry_price=Decimal("100"), sl_price=Decimal("125"),
                       tp_price=Decimal("87.5"), status="OPEN", opened_at=datetime.fromtimestamp(old / 1000, timezone.utc)))
        db.commit()
    env["base"](); env["k"]["XUSDT"] = [bar(i, 100, 101, 99, 100) for i in range(-1990, 0)] + [bar(0, 100, 100, 95, 96), bar(1, 96, 97, 95, 96)]
    env["now"] = T0 + 2 * H1 + 1
    CW.run_pump_flip_confirm_once()
    with CW.SessionLocal() as db:
        got = db.query(Row).filter(Row.mode == "cfm4h03").order_by(Row.entry_ts).all()
        assert [(r.entry_ts, r.status) for r in got] == [(old, "OPEN"), (T0 + H1, "OPEN")] and env["calls"] == 2
