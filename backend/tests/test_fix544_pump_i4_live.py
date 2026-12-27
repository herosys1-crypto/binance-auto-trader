"""Fix 544 — 급등 정점 지표 합의(i4) 실주문: 기본 꺼짐 · 누적 손실 멈춤 · 한 신호 한 번. Fix 548 부터 2배·확장·25% 사다리 · 1번과 함께 켤 수 있다."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.services import family_loss_breaker as FB
from app.services import pump_flip_live as L
from app.workers import pump_flip_i4_live_worker as LW
from app.workers import pump_flip_worker as W
from tests.test_fix384_family_loss_breaker import NOW as BNOW, _DB, strat
from tests.test_fix501_pump_flip_live import FakeDB, FakeSI, _START_OK, _svc, created_si
from tests.test_fix506_507_pump_flip_watch_retry import FakeRedis

NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)
F = L.FAM_I4
EV = {"type": "open", "side": "SHORT", "price": 100.0, "sl": 130.0, "tp": 87.5, "t": 1, "sig_t": 0}
OK = {"ok": True, "why": "", "margin": 600.0, "loss_limit": 960.0, "max_concurrent": 3, "fam": F.key, "sides": "SHORT"}
READY = {"pumpflipi4_mode": "on", "pumpflipi4_margin_usdt": "600", "pumpflipi4_loss_breaker_usdt": "960"}
H4_READY = {"pumpflip_mode": "on", "pumpflip_margin_usdt": "1000", "pumpflip_loss_breaker_usdt": "1500"}


@pytest.fixture
def settings(monkeypatch):
    store = {}
    monkeypatch.setattr(L, "_s", lambda db, k: store.get(k, "0" if k == L.S_WAIT else None))      # Fix 573: 이 파일·565 시험 = 옛 즉시 진입(대기 0)
    return store


def test_default_off_and_needs_every_switch(settings):
    assert L.live_params(None, F)["ok"] is False
    for k in READY:
        settings.clear(); settings.update({q: v for q, v in READY.items() if q != k})
        assert L.live_params(None, F)["ok"] is False, k
    settings.update(READY)
    p = L.live_params(None, F)
    assert p["ok"] and p["sides"] == "SHORT" and p["max_concurrent"] == 3
    assert L.SETTINGS["pumpflipi4_mode"][0] == "shadow" and L.SETTINGS["pumpflipi4_margin_usdt"][0] == "0"


def test_both_methods_can_be_ready(settings):
    """Fix 548: 사장님 「나는 둘다 켜야 하는데」 — 서로의 준비 상태에 영향이 없다."""
    settings.update(READY); settings.update(H4_READY)
    p = L.live_params(None, F)
    assert p["ok"] is True and p["why"] == "" and L.live_params(None)["ok"] is True
    from app.services import auto_trading_halt as H
    assert H.family_exempt(None, "auto_pumpflipi4", "pumpflipi4") is True and H.family_exempt(None, "auto_pumpflip", "pumpflip") is True
    settings["pumpflipi4_mode"] = "shadow"
    assert L.live_params(None)["ok"] is True and H.family_exempt(None, "auto_pumpflipi4", "pumpflipi4") is False


def test_open_uses_validated_exit(monkeypatch, settings):
    settings.update({"pumpflip_tp1_roi": "35", "pumpflip_trailing_retrace_pct": "15"})       # Fix 548: 사다리 칸을 1번·3번도 쓴다
    monkeypatch.setattr(L, "_mainnet_account_id", lambda db: 3)
    created = []
    ok, why = L.open_live(FakeDB(), "XUSDT", EV, OK, svc_factory=_svc(created), active_fn=lambda db: [], now=NOW, price_now=100.5,
                          exec_factory=_START_OK, fam=F)
    assert ok, why
    si = created_si[-1]
    assert created[0]["entry_origin"] == "auto_pumpflipi4" and len(F.origin) <= 20 and si.entry_signal == "pumpflipi4"
    assert si.force_sl_enabled_override is True and si.force_sl_roi_override == Decimal("60.0") and si.tp1_pct_override == Decimal("35.0") and si.trailing_retrace_pct == Decimal("15.0")
    kw = L.template_kwargs("XUSDT", "SHORT", 600, NOW, F)
    assert kw["tp1_qty_ratio"] == 25 and kw["tp2_qty_ratio"] == 25 and kw["strategy_type"] == "pump_flipi4x" and kw["leverage"] == 2 and created[0]["leverage_override"] == 2
    for f in (L.FAM_4HX,):
        assert L.template_kwargs("XUSDT", "SHORT", 600, NOW, f)["tp1_qty_ratio"] == 25 and L.template_kwargs("X", "SHORT", 1, NOW, f)["leverage"] == 2 and not f.full_tp and f.s_extend is None


def test_open_refuses(monkeypatch, settings):
    monkeypatch.setattr(L, "_mainnet_account_id", lambda db: 3)
    c = []
    go = lambda ev=EV, px=100.0, act=(), p=OK: L.open_live(FakeDB(), "XUSDT", ev, p, svc_factory=_svc(c), active_fn=lambda db: list(act), now=NOW,   # noqa: E731
                                                           price_now=px, exec_factory=_START_OK, fam=F)[1]
    assert "강제청산" in go(dict(EV, sl=140.5)) and "범위 밖" in go(dict(EV, sl=150.0)) and "쫓지 않음" in go(px=96.9) and "현재가 없음" in go(px=None)
    assert "실주문 방향" in go(dict(EV, side="LONG", sl=60.0, tp=108.0)) and "불일치" in go(p=dict(OK, fam="pumpflip"))
    for sig in ("pumpflip", "pumpflip4hx", "pumpflipi4"):
        assert go(act=[FakeSI(symbol="XUSDT", entry_signal=sig)]) == "이미 보유"
    assert "동시 상한" in go(act=[FakeSI(symbol=s, entry_signal="pumpflipi4") for s in "ABC"]) and c == []


def test_wiring():
    from app.services import auto_control as AC, auto_entry_start as S, auto_family_registry as R, chart_gate_live as G
    assert R.family_for(strategy_type="pump_flipi4", template_name="PUMPFLIPI4_X", entry_origin="auto_pumpflipi4").key == "pumpflipi4"
    assert R.family_for(strategy_type="pump_flip", template_name="PUMPFLIP_X", entry_origin="auto_pumpflip").key == "pumpflip"
    assert R.FAMILY_DAILY_DEFAULT["pumpflipi4"] == 3 and G.FAMILY_DEFAULT["pumpflipi4"] == "off" and F.origin in S.WATCH_ORIGINS
    assert FB.usdt_key_for(F.key) == F.s_loss and FB.CUMULATIVE == {F.key: F.origin, "npl": "auto_npl"}
    p = [x for x in AC.panels() if x.fam == "pumpflipi4"][0]
    keys = [c.key for c in p.ctls] + [p.gate.key]
    assert len(keys) == len(set(keys)) and {F.s_mode, F.s_margin, F.s_maxc, F.s_loss, F.s_extend} <= set(keys)
    src = open("app/workers/scheduler_runner.py", encoding="utf-8").read()
    a, b = src.index("        run_pump_flip_confirm_once()"), src.index("        run_pump_flip_i4_live_once()")
    assert a < b < a + 400 and src.count("run_pump_flip_i4_live_once()") == 1


# ---------- 누적 손실 멈춤 ----------
I4 = dict(stype="pump_flipi4", origin="auto_pumpflipi4")


@pytest.fixture
def trips(monkeypatch):
    got = []
    monkeypatch.setattr(FB, "FORCE_OFF", None)
    monkeypatch.setattr(FB, "_trip", lambda k, label, st: got.append((k, st["pnl"])))
    monkeypatch.setattr(FB, "datetime", type("D", (datetime,), {"now": staticmethod(lambda tz=None: BNOW)}))
    from app.services import auto_trading_halt as H
    monkeypatch.setattr(H, "FORCE_HALT", False)
    return got


def _chk(db):
    return FB.check(db, strategy_type="pump_flipi4", template_name="x", entry_origin="auto_pumpflipi4", symbol="AUSDT", side="SHORT")


def test_cumulative_loss_stops_even_months_apart(trips):
    lim = {"pumpflipi4_loss_breaker_usdt": "960"}
    _chk(_DB(lim, [strat(-485, 90, **I4), strat(+100, 60, **I4), strat(-485, 2, **I4)]))                   # 누적 −870
    assert trips == []
    with pytest.raises(ValueError, match="누적"):
        _chk(_DB(lim, [strat(-485, 90, **I4), strat(-485, 2, **I4)]))                                      # 석 달 간격 두 번 = −970
    assert trips == [("pumpflipi4", -970.0)]
    released = {**lim, "pumpflipi4_loss_breaker": ("0", BNOW - timedelta(days=1))}                         # 사장님이 푼 뒤부터 다시 센다
    _chk(_DB(released, [strat(-485, 90, **I4), strat(-485, 2, **I4)]))
    with pytest.raises(ValueError):
        _chk(_DB({**lim, "pumpflipi4_loss_breaker": "1"}))
    st = FB.all_states(_DB(lim, [strat(-485, 90, **I4), strat(-485, 2, **I4), strat(-9, 2)]), ["pumpflipi4", "bottom_long"], now=BNOW)
    assert (st["pumpflipi4"]["pnl"], st["pumpflipi4"]["n"]) == (-970.0, 2) and st["bottom_long"]["pnl"] == -9.0   # 화면 = 판정


def test_cumulative_fails_closed(trips, monkeypatch):
    with pytest.raises(ValueError):                                         # 공용 차단기를 꺼도 이 가족은 멈춘다
        _chk(_DB({"pumpflipi4_loss_breaker_usdt": "960", "family_loss_breaker_enabled": "0"}, [strat(-970, 50, **I4)]))
    monkeypatch.setattr(FB, "state", lambda db, k: (_ for _ in ()).throw(RuntimeError("db")))
    with pytest.raises(ValueError, match="조회 실패"):
        _chk(_DB())
    assert FB.check(_DB(), strategy_type="pump_flip", template_name="x", entry_origin="auto_pumpflip", symbol="A", side="SHORT") is None   # 다른 가족은 지금 그대로


# ---------- 워커 ----------
T = 1_790_000_000_000 // W.H4 * W.H4


@pytest.fixture
def env(monkeypatch, settings):
    from sqlalchemy import BigInteger, create_engine
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import Session
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    import app.integrations.binance.client as B
    import app.services.notification_service as N

    @compiles(BigInteger, "sqlite")
    def _bi(t, c, **kw):   # noqa: ANN001
        return "INTEGER"
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True); Row.__table__.create(eng)
    st = {"now": T + 120_000, "ban": 0, "opened": [], "tg": [], "r": FakeRedis(), "rec": {"n": 0, "wins": 0, "sum": 0.0}}
    monkeypatch.setattr(LW, "SessionLocal", lambda: Session(eng))
    monkeypatch.setattr(W, "_now_ms", lambda: st["now"])
    monkeypatch.setattr(W, "_last_price", lambda bc, s: 100.0)
    monkeypatch.setattr(B, "get_ip_ban_remaining_sec", lambda: st["ban"])
    monkeypatch.setattr(B, "BinanceClient", lambda **kw: None)
    monkeypatch.setattr("app.core.redis_client.get_redis_client", lambda: st["r"])
    monkeypatch.setattr(LW, "record", lambda db, fam: st["rec"])
    monkeypatch.setattr(L, "confirmed_coin", lambda db, sym: (True, ""))                                  # Fix 550 은 test_fix550 에서
    monkeypatch.setattr(N, "NotificationService", lambda db: type("S", (), {"send_system_alert": lambda self, title, body: st["tg"].append(body)})())
    monkeypatch.setattr(L, "open_live", lambda db, sym, ev, p, price_now=None, fam=None: st["opened"].append((sym, ev, p["ok"], fam.key)) or (True, "#1"))

    def row(sym="XUSDT", mode="cfm4hh2", t=T, status="OPEN", side="SHORT"):
        with Session(eng) as db:
            db.add(Row(mode=mode, symbol=sym, side=side, signal_ts=T - 3 * W.H4, entry_ts=t, entry_price=Decimal("100"), sl_price=Decimal("130"),
                       tp_price=Decimal("87.5"), status=status, opened_at=W._dt(t))); db.commit()
    st["row"] = row
    return st


def test_worker_orders_once_per_signal(env, settings):
    env["row"]()
    s = LW.run_family(F)
    assert s["ready"] is False and env["opened"] == [] and env["tg"] == []                   # 기본 = 주문 없음
    settings.update(READY)
    s = LW.run_family(F)
    sym, ev, ok, fam = env["opened"][0]
    assert s["opened"] == 1 and (sym, ok, fam) == ("XUSDT", True, "pumpflipi4")
    assert (ev["side"], ev["price"], ev["sl"], ev["tp"], ev["t"]) == ("SHORT", 100.0, 130.0, 87.5, T)
    assert len(env["tg"]) == 1 and "진입 #1" in env["tg"][0]
    env["now"] += 11 * 60_000                                                               # :13 두 번째 실행 — 다시 사지 않는다
    assert LW.run_family(F)["rows"] == 0 and len(env["opened"]) == 1 and len(env["tg"]) == 1
    assert LW.board_line(env["r"].get("pumpflipi4:last")).startswith("실주문 준비됨 · 2배·−58% 에서 50% 확장 · ")


def test_worker_ignores_everything_else(env, settings):
    settings.update(READY)
    env["row"]("A", t=T - W.H4); env["row"]("B", status="CLOSED"); env["row"]("C", mode="cfm4xi4"); env["row"]("D", mode="cfm4h03"); env["row"]("E", mode="shadow"); env["row"]("F", mode="cfm4hi4"); env["row"]("I", mode="cfm4hn1"); env["row"]("J", mode="cfm4hs6"); env["row"]("K", mode="cfm4hh3"); env["row"]("M", mode="cfm4xh2"); env["row"]("N", mode="cfm4hg2")
    env["row"]("G", side="LONG"); env["row"]("H", t=T + 3_600_000)
    assert LW.run_family(F)["rows"] == 0
    env["row"]("X"); env["ban"] = 30
    assert LW.run_family(F)["rows"] == 0
    assert env["opened"] == []


def test_worker_isolates_errors_and_needs_mark(env, settings, monkeypatch):
    settings.update(READY)
    env["row"]("A"); env["row"]("B")
    real = L.open_live
    monkeypatch.setattr(L, "open_live", lambda db, sym, *a, **k: (_ for _ in ()).throw(RuntimeError("x")) if sym == "A" else real(db, sym, *a, **k))
    s = LW.run_family(F)
    assert (s["opened"], s["refused"]) == (1, 1) and [o[0] for o in env["opened"]] == ["B"] and "사람 확인" in env["tg"][0]
    env["row"]("C")
    monkeypatch.setattr(env["r"], "set", lambda *a, **k: (_ for _ in ()).throw(ConnectionError()))
    s = LW.run_family(F)                                                      # 표식을 못 남기면 주문하지 않는다
    assert s["opened"] == 0 and len(env["opened"]) == 1


def test_record_text():
    assert "0건" in LW.record_text({"n": 0}) and LW.board_line(None) is None
    assert "재검토" not in LW.record_text({"n": 19, "wins": 19, "sum": 5}) and "재검토" not in LW.record_text({"n": 201, "wins": 180, "sum": 5})   # 89.55%
    assert "재검토" not in LW.record_text({"n": 25, "wins": 23, "sum": -5}) and "재검토 조건 충족" in LW.record_text({"n": 20, "wins": 18, "sum": 5})


def test_worker_rechecks_age_right_before_order(env, settings, monkeypatch):
    """앞 종목·잠금 대기로 30분을 넘기면 주문하지 않는다 (교차 감사)."""
    settings.update(READY); env["row"]()
    real = L.with_open_lock

    def slow(r, fn, **k):
        env["now"] += 31 * 60_000
        return real(r, fn, **k)
    monkeypatch.setattr(L, "with_open_lock", slow)
    s = LW.run_family(F)
    assert s["refused"] == 1 and env["opened"] == [] and "쫓지 않음" in env["tg"][0]
