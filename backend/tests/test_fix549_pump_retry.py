"""Fix 549 — 급등 정점 손절 뒤 꼭대기 근처 재진입 그림자 (순수 함수 + 워커 + 불변식)."""
from __future__ import annotations

import ast
import importlib.util
import pathlib
import random
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from hypothesis import given, settings, strategies as hs

from app.services import pump_flip_confirm as C
from app.services import pump_flip_retry as R
from app.workers import pump_flip_retry_worker as RW
from app.workers import pump_flip_worker as W

H1, M15 = R.H1, R.M15
T0 = 1_796_400_000_000 // (4 * H1) * 4 * H1
P = R.Params()


def path(steps, start=100.0, vols=None, t=T0 - R.WARM * M15):
    """15분 종가 변화율 목록 → 이어진 봉."""
    out, c = [], start
    for i, d in enumerate(steps):
        o, c = c, c * (1 + d)
        out.append({"t": t + i * M15, "o": o, "h": max(o, c) * 1.001, "l": min(o, c) * 0.999, "c": c, "v": (vols[i] if vols else 100.0), "done": True})
    return out


def spike(n_after=80, up=12, seed=1):
    """잔잔 → 손절 뒤 급등(거래량 폭발) → 꺾이며 거래량 감소."""
    g = random.Random(seed)
    steps = [g.uniform(-.002, .002) for _ in range(R.WARM)] + [.03] * up + [-.012] * (n_after - up)
    vols = [100.0] * R.WARM + [1500.0] * up + [120.0] * (n_after - up)
    return path(steps, vols=vols)


REF = 100.0


def test_enters_after_volume_fades_and_15m_turns():
    b = spike()
    ts, px, pk = R.find_retry(b, T0, REF, P)
    i = next(k for k, x in enumerate(b) if x["t"] == ts)
    assert px == b[i]["o"] and pk == max(x["h"] for x in b[R.WARM:i]) and pk >= REF * 1.2 and ts > T0 + 12 * M15
    assert R.find_retry(b, T0, REF * 1.3, P) is None                                          # 손절가보다 20% 더 오르지 않았다
    quiet = [{**x, "v": 100.0} for x in b]
    assert R.find_retry(quiet, T0, REF, P) is None                                            # 거래량 폭발이 없었다
    hot = [{**x, "v": 1500.0 if x["t"] >= T0 else x["v"]} for x in b]
    assert R.find_retry(hot, T0, REF, P) is None                                              # 터진 뒤 줄지 않았다


def test_next_open_not_ready_gap_void_expired_nodata():
    b = spike()
    ts, px, _ = R.find_retry(b, T0, REF, P)
    i = next(k for k, x in enumerate(b) if x["t"] == ts)
    assert R.find_retry(b[:i], T0, REF, P) is None                                            # 다음 봉이 아직 안 열렸다
    run = {**b[i], "done": False, "h": px * 5, "c": px * 5}
    assert R.find_retry(b[:i] + [run], T0, REF, P)[:2] == (ts, px)                            # 진행 중 봉은 시가만 쓴다
    assert R.find_retry(b[:i - 1] + b[i:], T0, REF, P) is None                                # 빠진 봉 뒤는 믿지 않는다
    cut = b[:R.WARM + 3] + [{**x, **{k: x[k] / 8 for k in "ohlc"}} for x in b[R.WARM + 3:]]
    assert R.find_retry(cut, T0, REF, P) == "void"                                            # 8:1 계약 변경
    assert R.find_retry(b[R.WARM - 50:], T0, REF, P) == "nodata"
    assert R.find_retry(path([0.0] * (R.WARM + 60)), T0, REF, R.Params(wait_h=12)) == "expired"


def test_short_history_waits_for_full_volume_average():
    """상장 직후 — 앞 84시간이 모자라면 잘린 평균으로 판정하지 않는다."""
    b = spike()
    ts = R.find_retry(b, T0, REF, P)[0]
    short = [x for x in b if x["t"] >= ts - 84 * H1]                        # 마지막 마감 시간의 순번 = 83
    assert R.find_retry(short, T0, REF, P) is None or R.find_retry(short, T0, REF, P)[0] > ts
    assert R.find_retry([x for x in b if x["t"] >= ts - 90 * H1], T0, REF, P)[0] == ts


def test_fresh_definition(monkeypatch):
    """②③ 이 이어지는 동안 문턱·free 가 뒤늦게 풀리면 들어간다 · 시작부터 줄곧 맞으면 한 번 풀릴 때까지 기다린다 (연구와 같은 정의)."""
    b = spike()
    ts = R.find_retry(b, T0, REF, P)[0]
    late = R.find_retry(b, T0, REF, P, None, ts + M15)
    assert late[0] == ts + M15                                              # free 때문에 한 봉 늦게, 같은 약세 구간에서
    assert R.find_retry(b, T0, REF, P, ts, 0) is None or R.find_retry(b, T0, REF, P, ts, 0)[0] > ts + M15      # 앞 시도 진입 뒤엔 한 번 풀려야


def test_open_row_always_ends_within_one_hour_bar_request():
    """60일에 「기한」 — 1시간봉 조회 한도(1,500개) 안에서 반드시 닫힌다."""
    b = path([0.0] * 8, t=T0)
    flat = [{"t": T0 + i * H1, "o": 100.0, "h": 100.1, "l": 99.9, "c": 100.0, "v": 1.0, "done": True} for i in range(1, 1500)]
    z = R.replay(100.0, 130.0, R.first_hour(b, 100.0, T0, T0 + H1), flat)
    assert z["why"] == "기한" and (z["closed_ts"] - T0) / H1 <= 1440


def test_stop_price_and_params_bounds():
    assert R.stop_price(90, 100, P) == pytest.approx(103) and R.stop_price(100, 100, P) == pytest.approx(103)
    assert R.stop_price(50, 100, P) == pytest.approx(65) and R.stop_price(100, 99, P) == pytest.approx(103)
    for bad in ("{x", "[1]", '{"rise": -1, "tries": 9, "vol_cut": 3}', '{"vol_mul": true, "wait_h": "a"}', None):
        assert R.Params.from_raw(bad) == P
    assert R.Params.from_raw('{"tries": 2}').tries == 2 and R.slipped(10) == 6 and R.slipped(-99) == -100


steps_s = hs.lists(hs.floats(-.06, .07), min_size=20, max_size=120)


@settings(max_examples=60, deadline=None)
@given(steps_s, hs.integers(0, 10_000), hs.floats(.5, 2))
def test_no_lookahead_and_entry_invariants(steps, seed, other):
    """I1 진입은 그 시각까지의 봉만으로 정해진다 · I2 꼭대기 ≥ 손절가×1.2 · I3 손절가는 진입가 위 3~30% · I4 free 전에는 들어가지 않는다."""
    g = random.Random(seed)
    b = path([g.uniform(-.003, .003) for _ in range(R.WARM)] + [.03] * 10 + steps,
             vols=[100.0] * R.WARM + [2000.0] * 10 + [g.choice((50.0, 300.0, 3000.0)) for _ in steps])
    z = R.find_retry(b, T0, REF, P)
    if not isinstance(z, tuple):
        return
    ts, px, pk = z
    fut = [x if x["t"] < ts else {**x, "o": x["o"], "h": x["h"] * max(1, other), "l": x["l"] * min(1, other), "c": x["c"] * other, "v": 9e9} if x["t"] == ts else {**x, "v": 1.0} for x in b]
    assert R.find_retry([x for x in fut if x["t"] <= ts], T0, REF, P) == z
    assert pk >= REF * 1.2 and T0 < ts < T0 + P.wait_h * H1
    sl = R.stop_price(px, pk, P)
    assert px * 1.0299 <= sl <= px * 1.3001
    z2 = R.find_retry(b, T0, REF, P, ts, ts + 2 * H1)
    assert not isinstance(z2, tuple) or (z2[0] >= ts + 2 * H1 and z2[2] >= pk)


def test_no_lookahead_test_is_not_vacuous():
    assert isinstance(R.find_retry(spike(), T0, REF, P), tuple)


# ---------- 워커 ----------
@pytest.fixture()
def env(monkeypatch):
    from sqlalchemy import BigInteger, create_engine
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import Session
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    import app.integrations.binance.client as B
    import app.services.notification_service as N

    @compiles(BigInteger, "sqlite")
    def _bi(t, c, **kw):   # noqa: ANN001
        return "INTEGER"
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Row.__table__.create(eng)
    st = {"now": T0, "set": {}, "k": {}, "ban": 0, "calls": 0, "tg": [], "bad": set()}
    monkeypatch.setattr(RW, "SessionLocal", lambda: Session(eng))
    monkeypatch.setattr(W, "_setting", lambda db, k, d: st["set"].get(k, d))
    monkeypatch.setattr(W, "_now_ms", lambda: st["now"])
    monkeypatch.setattr(B, "get_ip_ban_remaining_sec", lambda: st["ban"])

    class BC:
        def __init__(self, **kw): assert not kw["api_key"]

        def get_klines(self, symbol, interval, limit, start_time=None):
            st["calls"] += 1
            if symbol in st["bad"]:
                raise RuntimeError("x")
            b = st["k"].get(symbol, [])
            if interval == "1h":
                q = [b[i:i + 4] for i in range(0, len(b) - 3, 4)]
                b = [{"t": z[0]["t"], "o": z[0]["o"], "h": max(x["h"] for x in z), "l": min(x["l"] for x in z), "c": z[3]["c"], "v": 1.0} for z in q]
            return [[x["t"], *(str(x[q]) for q in "ohlcv"), 0, "0"] for x in b if start_time <= x["t"] <= st["now"]][:limit]
    monkeypatch.setattr(B, "BinanceClient", BC)
    monkeypatch.setattr("app.core.redis_client.get_redis_client", lambda: type("R", (), {"setex": lambda *a: None})())
    monkeypatch.setattr(N, "NotificationService", lambda db: type("S", (), {"send_system_alert": lambda self, title, body: st["tg"].append((title, body))})())

    def parent(sym="XUSDT", mode="cfm4hg2", why="손절·확장", status="CLOSED"):
        with Session(eng) as db:
            db.add(Row(mode=mode, symbol=sym, side="SHORT", signal_ts=T0 - 40 * H1, entry_ts=T0 - 20 * H1, entry_price=Decimal("71"), sl_price=Decimal("92"),
                       tp_price=Decimal("60"), status=status, exit_price=Decimal("100"), exit_reason=why, roi_pct=Decimal("-90"),
                       opened_at=W._dt(T0 - 20 * H1), closed_at=W._dt(T0))); db.commit()

    def rows():
        with Session(eng) as db:
            return {(r.mode, r.symbol): r for r in db.query(Row).all()}
    st["parent"], st["rows"] = parent, rows
    return st


def double_top():
    """첫 재진입은 다시 급등해 손절, 두 번째 꼭대기에서 다시 들어가 크게 내린다."""
    g = random.Random(3)
    seg = [(.03, 12, 1500.), (-.008, 26, 120.), (.03, 24, 3000.), (-.008, 30, 120.), (-.02, 60, 100.), (.002, 200, 100.)]
    return path([g.uniform(-.002, .002) for _ in range(R.WARM)] + [d for d, n, _ in seg for _ in range(n)], vols=[100.] * R.WARM + [v for _, n, v in seg for _ in range(n)])


def test_worker_retries_after_stop_and_catch_up_is_identical(env):
    """15분마다 돌린 것 = 한 번에 돌린 것 · 첫 시도 손절 → 두 번째 시도 · 부모 행 불변 · 다시 돌려도 중복 없음."""
    env["parent"]("AUSDT"); env["k"]["AUSDT"] = double_top()
    for q in range(1, 240):
        env["now"] = T0 + q * M15 + 480_000
        assert RW.run_pump_flip_retry_once()["failed"] == 0
    env["parent"]("BUSDT"); env["k"]["BUSDT"] = double_top()
    RW.run_pump_flip_retry_once()
    r = env["rows"]()
    key = lambda k: (int(k.entry_ts), k.entry_price, k.sl_price, k.status, k.exit_price, k.exit_reason, k.roi_pct, k.closed_at)      # noqa: E731
    a = {m: key(v) for (m, s), v in r.items() if s == "AUSDT" and m.startswith("rt")}
    assert a == {m: key(v) for (m, s), v in r.items() if s == "BUSDT" and m.startswith("rt")}
    assert set(a) == {"rt4hg1", "rt4hg2"}
    assert a["rt4hg1"][5] == "손절" and a["rt4hg1"][6] < 0 and a["rt4hg2"][5] == "추적" and a["rt4hg2"][6] > 0
    assert a["rt4hg2"][0] >= RW._ms(a["rt4hg1"][7])                                            # 앞 시도가 닫힌 뒤에만
    p = r["cfm4hg2", "AUSDT"]
    assert p.status == "CLOSED" and float(p.roi_pct) == -90 and float(p.exit_price) == 100
    n = len(r); RW.run_pump_flip_retry_once(); assert len(env["rows"]()) == n
    assert any("재진입 1번째" in b and "지난 기록" not in b for _, b in env["tg"]) and "지난 기록 채움" in env["tg"][-1][1]
    assert any("1%씩 밀리면" in b for _, b in env["tg"])


def test_worker_sources_filters_off_ban_isolation(env):
    for s, m, w in (("AUSDT", "cfm4h00", "손절"), ("BUSDT", "cfm4xg2", "손절"), ("CUSDT", "cfm4x00", "손절"), ("DUSDT", "cfm4hg2", "추적"), ("EUSDT", "cfm4hs6", "손절"), ("FUSDT", "cfm4hg2", "손절")):
        env["parent"](s, m, w); env["k"][s] = double_top()
    env["now"] = T0 + 200 * M15
    env["set"]["pumpflip_retry_mode"] = "off"
    assert RW.run_pump_flip_retry_once()["skipped"] == "off" and env["calls"] == 0
    env["set"].clear(); env["ban"] = 9
    assert RW.run_pump_flip_retry_once()["skipped"] == "ip_ban" and env["calls"] == 0
    env["ban"] = 0; env["bad"].add("FUSDT")
    s = RW.run_pump_flip_retry_once()
    assert s["failed"] == 1 and s["parents"] == 4
    assert {k for k in env["rows"]() if k[0].startswith("rt")} == {("rt4h01", "AUSDT"), ("rt4h02", "AUSDT"), ("rt4xg1", "BUSDT"), ("rt4xg2", "BUSDT"), ("rt4x01", "CUSDT"), ("rt4x02", "CUSDT")}
    assert not env["tg"]                                                                       # 알림은 1번 지금 방식만


def test_worker_records_missed_once_and_open_row_survives_window(env):
    env["parent"](); env["k"]["XUSDT"] = path([0.0] * (R.WARM + 1000))
    env["now"] = T0 + 100 * H1
    assert RW.run_pump_flip_retry_once()["waiting"] == 1 and len(env["rows"]()) == 1
    env["now"] = T0 + 241 * H1
    assert RW.run_pump_flip_retry_once()["missed"] == 1
    m = env["rows"]()["rt4hg1", "XUSDT"]
    assert (m.status, m.exit_reason, m.roi_pct) == ("CLOSED", "미진입", None)
    c = env["calls"]
    assert RW.run_pump_flip_retry_once()["missed"] == 0 and env["calls"] == c
    env["parent"]("YUSDT"); env["k"]["YUSDT"] = spike(40) + path([0.0] * 1200, 100.0, t=T0 + 40 * M15)
    top = env["k"]["YUSDT"][R.WARM + 39]["c"]
    env["k"]["YUSDT"] = env["k"]["YUSDT"][:R.WARM + 40] + path([0.0] * 1200, top, t=T0 + 40 * M15) + path([-.01] * 40 + [.01] * 40, top, t=T0 + 1240 * M15)
    env["now"] = T0 + 230 * H1; RW.run_pump_flip_retry_once()
    assert env["rows"]()["rt4hg1", "YUSDT"].status == "OPEN"
    env["now"] = T0 + 330 * H1; RW.run_pump_flip_retry_once()                                  # 창이 지났어도 열린 시도는 끝까지
    assert env["rows"]()["rt4hg1", "YUSDT"].exit_reason == "추적"


def test_no_order_code_registered_and_invisible_to_live():
    root = pathlib.Path(__file__).resolve().parents[1] / "app"
    for f in ("services/pump_flip_retry.py", "workers/pump_flip_retry_worker.py"):
        for n in ast.walk(ast.parse((root / f).read_text(encoding="utf-8"))):
            mods = [n.module or ""] + [a.name for a in n.names] if isinstance(n, ast.ImportFrom) else [a.name for a in n.names] if isinstance(n, ast.Import) else []
            assert not any(w in m for m in mods for w in ("pump_flip_live", "execution", "strategy_service", "strategy_instance", "copy_orders", "i4_live"))
    assert 'guarded_job("pump_flip_retry"' in (root / "workers/scheduler_runner.py").read_text(encoding="utf-8")
    from app.api.v1.strategy_activity import NOTE_KEYS, SHADOW_MODES
    from app.workers.pump_flip_i4_live_worker import ROW_MODES
    assert all(len(m) <= 8 for m in RW.MODES) and set(RW.MODES) <= set(SHADOW_MODES) and set(NOTE_KEYS) == set(SHADOW_MODES)
    assert not set(RW.MODES) & set(ROW_MODES.values()) and set(RW.SOURCES) <= {f + a for f in ("cfm4h", "cfm4x") for a in C.ARMS}


def test_verdict_rules():
    d = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "entry_condition_study" / "pump_retry_verdict.py"
    spec = importlib.util.spec_from_file_location("_v549", d); V = importlib.util.module_from_spec(spec); spec.loader.exec_module(V)
    from types import SimpleNamespace as N
    t = int(V.SINCE.timestamp() * 1000) + 1
    mk = lambda m, s, ts, roi, st="CLOSED", sig=1: N(mode=m, symbol=s, signal_ts=sig, entry_ts=ts, roi_pct=roi, status=st)      # noqa: E731
    ev = V.events([mk("rt4h01", "A", t, 50), mk("rt4hg1", "A", t + 5, -10), mk("rt4hg2", "A", t + 9, 30), mk("rt4hg1", "B", t - 9, 9), mk("rt4hg1", "C", t, None),
                   mk("rt4hg1", "D", t, 5, "OPEN")], R.slipped)
    assert [(x[1], x[2], x[3]) for x in ev] == [("rt4hg", "A", 10 * (-14 + 26))]               # 같은 종목 겹침은 한 번 · 시도 합침 · 밀린 값
    assert V.verdict([100] * 24)["판정"] == "표본 부족" and V.verdict([100] * 25)["판정"] == "통과" and V.verdict([-1] * 25)["판정"] == "채택 안 함"
    assert V.verdict([1000, 1000] + [-50] * 25)["판정"] == "보류"
