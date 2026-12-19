"""Fix 544 급등 정점 지표 합의 실주문 불변식 (Hypothesis).

K1 (Fix 548: 둘 다 켤 수 있다) 두 가족의 준비 상태는 서로 독립 · i4 준비됨 = 모드 on + 증거금 + 손실 한도가 모두 있다.
K2 누적 멈춤: 막힘 ⇔ (이미 막힘) 또는 (마지막으로 푼 뒤 끝난 거래의 합 < −한도). 거래 사이 간격·다른 가족 거래와 무관.
K3 주문 숫자(2배): 손절 ROI = 가격폭 × 2 이고 80 을 넘지 않는다 · 첫 익절 = 공용 사다리 칸. 넘으면 주문이 없다.
K4 주문 워커가 어떤 순서·시각으로 몇 번 돌아도 한 신호(행)는 많아야 한 번 주문되고, 진입 시각에서 30분이 지난 행은 주문되지 않는다.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

hyp = pytest.importorskip("hypothesis")
from hypothesis import given  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from app.services import family_loss_breaker as FB  # noqa: E402
from app.services import pump_flip_live as L  # noqa: E402
from tests.test_fix384_family_loss_breaker import NOW as BNOW, _DB, strat  # noqa: E402
from tests.test_fix501_pump_flip_live import FakeDB, _START_OK, _svc, created_si  # noqa: E402

F = L.FAM_I4
MODE = st.sampled_from([None, "off", "shadow", "on", "ON", "x"])
NUM = st.sampled_from([None, "", "0", "-5", "nan", "600", "20000", "abc"])


@given(MODE, NUM, NUM, MODE, NUM, NUM)
def test_k1_independent(m4, a4, b4, mi, ai, bi):
    s = {"pumpflip_mode": m4, "pumpflip_margin_usdt": a4, "pumpflip_loss_breaker_usdt": b4,
         "pumpflipi4_mode": mi, "pumpflipi4_margin_usdt": ai, "pumpflipi4_loss_breaker_usdt": bi}
    orig, L._s = L._s, lambda db, k: s.get(k)
    try:
        x, y = L.live_params(None), L.live_params(None, F)
        own = str(mi).lower() == "on" and ai == "600" and bi in ("600", "20000")
        assert y["ok"] == own and x["ok"] == (str(m4).lower() == "on" and a4 == "600" and b4 in ("600", "20000")) and bool(y["why"]) != y["ok"]
    finally:
        L._s = orig


TRADE = st.tuples(st.integers(-900, 400), st.integers(1, 30_000), st.booleans())      # 80년 전 거래까지 = 「최근 N일」 창이 없다는 성질


@given(st.lists(TRADE, max_size=15), st.integers(100, 3000), st.one_of(st.none(), st.integers(1, 30_000)), st.booleans())
def test_k2_cumulative_stop(trades, limit, reset_days, latched):
    from app.services import auto_trading_halt as H
    kv = {"pumpflipi4_loss_breaker_usdt": str(limit)}
    if latched:
        kv["pumpflipi4_loss_breaker"] = "1"
    elif reset_days is not None:
        kv["pumpflipi4_loss_breaker"] = ("0", BNOW - timedelta(days=reset_days, hours=12))
    rows = [strat(p, d, stype="pump_flipi4", origin="auto_pumpflipi4") if mine else strat(p, d) for p, d, mine in trades]
    keep = FB.FORCE_OFF, H.FORCE_HALT, FB._trip, FB.datetime
    FB.FORCE_OFF, H.FORCE_HALT, FB._trip = None, False, lambda *a: None
    FB.datetime = type("D", (datetime,), {"now": staticmethod(lambda tz=None: BNOW)})
    try:
        since = None if latched else reset_days
        total = sum(p for p, d, mine in trades if mine and (since is None or d <= since))
        try:
            FB.check(_DB(kv, rows), strategy_type="pump_flipi4", template_name="x", entry_origin="auto_pumpflipi4", symbol="A", side="SHORT")
            blocked = False
        except ValueError:
            blocked = True
        assert blocked == (latched or total < -limit)
    finally:
        FB.FORCE_OFF, H.FORCE_HALT, FB._trip, FB.datetime = keep


@given(st.floats(1e-6, 1e5), st.floats(0.01, 1.2), st.floats(0.01, 0.6), st.floats(-0.06, 0.06))
def test_k3_order_numbers(px, sl, tp, drift):
    orig, L._mainnet_account_id, s0, L._s = L._mainnet_account_id, lambda db: 3, L._s, lambda db, k: None
    created: list = []
    try:
        ev = {"type": "open", "side": "SHORT", "price": px, "sl": px * (1 + sl), "tp": px * (1 - tp), "t": 1, "sig_t": 0}
        p = {"ok": True, "why": "", "margin": 600.0, "loss_limit": 960.0, "max_concurrent": 3, "fam": F.key, "sides": "SHORT"}
        ok, _ = L.open_live(FakeDB(), "XUSDT", ev, p, svc_factory=_svc(created), active_fn=lambda db: [], price_now=px * (1 + drift),
                            exec_factory=_START_OK, fam=F, now=datetime(2026, 12, 15, tzinfo=timezone.utc))
        if not ok:
            assert not created and (sl > 0.3999 or tp > 0.4999 or abs(drift) > 0.0299)
            return
        si = created_si[-1]
        assert Decimal("0") < si.force_sl_roi_override <= Decimal("80.0001") and abs(drift) <= 0.0301
        assert float(si.force_sl_roi_override) == pytest.approx(sl * 200, abs=1e-3) and float(si.tp1_pct_override) == 25.0
    finally:
        L._mainnet_account_id, L._s = orig, s0


@given(st.lists(st.integers(0, 90), min_size=1, max_size=5), st.lists(st.integers(0, 130), min_size=1, max_size=8), st.sets(st.integers(0, 4)))
def test_k4_once_per_signal(entries, runs, stock):
    from sqlalchemy import BigInteger, create_engine
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import Session
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    from app.workers import pump_flip_i4_live_worker as LW
    from app.workers import pump_flip_worker as W
    import app.integrations.binance.client as B
    import app.services.notification_service as N
    from tests.test_fix506_507_pump_flip_watch_retry import FakeRedis
    compiles(BigInteger, "sqlite")(lambda t, c, **kw: "INTEGER")
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True); Row.__table__.create(eng)
    t0, red, got, now = 1_790_000_000_000, FakeRedis(), [], [0]
    with Session(eng) as db:
        for i, m in enumerate(entries):
            t = t0 + m * 60_000
            db.add(Row(mode="cfm4hh2", symbol=f"S{i}", side="SHORT", signal_ts=t0, entry_ts=t, entry_price=Decimal(100), sl_price=Decimal(160),
                       tp_price=Decimal("87.5"), status="OPEN", opened_at=W._dt(t)))
        db.commit()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(LW, "SessionLocal", lambda: Session(eng)); mp.setattr(W, "_now_ms", lambda: now[0]); mp.setattr(W, "_last_price", lambda b, s: 100.0)
        mp.setattr(B, "get_ip_ban_remaining_sec", lambda: 0); mp.setattr(B, "BinanceClient", lambda **k: None)
        mp.setattr("app.core.redis_client.get_redis_client", lambda: red); mp.setattr(LW, "record", lambda db, fam=None: {"n": 0, "wins": 0, "sum": 0.0})
        mp.setattr(N, "NotificationService", lambda db: type("S", (), {"send_system_alert": lambda self, **k: None})())
        mp.setattr(L, "live_params", lambda db, fam=None: {"ok": True, "why": ""})
        mp.setattr(L, "wait_params", lambda db: {"pct": 0.0, "hours": 72.0})             # Fix 573: 옛 즉시 진입 모드의 성질
        mp.setattr(L, "open_live", lambda db, sym, ev, p, **k: got.append((sym, now[0] - ev["t"])) or (True, "#1"))
        mp.setattr(L, "confirmed_coin", lambda db, sym: (int(sym[1:]) not in stock, "코인 아님"))          # Fix 550: 코인 아닌 종목은 절대 안 산다
        for m in runs:
            now[0] = t0 + m * 60_000
            LW.run_pump_flip_i4_live_once()
    syms = [s for s, _ in got]
    assert len(syms) == len(set(syms)) and all(0 <= age <= LW.FRESH_MS for _, age in got)
    for i, m in enumerate(entries):
        assert (f"S{i}" in syms) == (i not in stock and any(0 <= r - m <= 30 for r in runs))


SIG = st.tuples(st.sets(st.sampled_from(["shadow", "cfm4hg2", "cfm4hh2"]), min_size=1), st.integers(0, 60), st.integers(0, 60),
                st.sets(st.sampled_from(["pump_flip", "pump_flipg2", "pump_flipi4x"])))


@given(st.lists(SIG, min_size=1, max_size=4), st.lists(st.integers(0, 130), min_size=1, max_size=8), st.sets(st.integers(0, 30), max_size=8))
def test_k5_now_and_confirm_buy_each_signal_once(sigs, runs, redis_fail):
    """⚡ Fix 565: 바로 진입(1차 행)·지표 확인(cfm4hg2)·3번(cfm4hh2)이 어떤 순서·시각·거절로 와도
    ① 한 신호는 많아야 한 번 산다 ② 한 갈래는 한 신호를 많아야 한 번 시도한다 ③ 산 뒤엔 다른 갈래가 시도하지 않는다
    ④ 바로 진입 행이 있고 바로 진입이 거절되지 않았고 시각이 맞았다면 산 쪽은 바로 진입이다(같은 회차에선 늘 먼저 돈다).
    redis_fail = 산 표식 쓰기 몇 번째 호출이 Redis 오류인지(무작위) — 오류가 나도 ①②③ 은 그대로, ④ 는 오류 없는 경우만."""
    from sqlalchemy import BigInteger, create_engine
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import Session
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    from app.workers import pump_flip_i4_live_worker as LW
    from app.workers import pump_flip_worker as W
    import app.integrations.binance.client as B
    import app.services.notification_service as N
    from tests.test_fix506_507_pump_flip_watch_retry import FakeRedis
    compiles(BigInteger, "sqlite")(lambda t, c, **kw: "INTEGER")
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True); Row.__table__.create(eng)
    t0, red, tried, bought, now = 1_790_000_000_000, FakeRedis(), [], [], [0]
    with Session(eng) as db:
        for i, (modes, m_now, m_cf, _) in enumerate(sigs):
            for mode in modes:
                t = t0 + (m_now if mode == "shadow" else m_now + m_cf) * 60_000      # 확인 진입은 바로 진입보다 늦거나 같다
                db.add(Row(mode=mode, symbol=f"S{i}", side="SHORT", signal_ts=t0 - i, entry_ts=t, entry_price=Decimal(100), sl_price=Decimal(120),
                           tp_price=Decimal("87.5"), status="OPEN", opened_at=W._dt(t)))
        db.commit()
    refuse = {f"S{i}": r for i, (_, _, _, r) in enumerate(sigs)}

    def op(db, sym, ev, p, fam=None, **k):
        tried.append((sym, fam.stype, now[0]))
        if fam.stype in refuse[sym]:
            return False, "거절"
        bought.append((sym, fam.stype))
        return True, "#1"
    real_set, calls = red.set, [0]

    def flaky(k, *a, **kw):
        if k.startswith("pumpflipi4:done:"):
            calls[0] += 1
            if calls[0] in redis_fail:
                raise ConnectionError("redis")
        return real_set(k, *a, **kw)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(red, "set", flaky)
        mp.setattr(LW, "SessionLocal", lambda: Session(eng)); mp.setattr(W, "_now_ms", lambda: now[0]); mp.setattr(W, "_last_price", lambda b, s: 100.0)
        mp.setattr(B, "get_ip_ban_remaining_sec", lambda: 0); mp.setattr(B, "BinanceClient", lambda **k: None)
        mp.setattr("app.core.redis_client.get_redis_client", lambda: red); mp.setattr(LW, "record", lambda db, fam=None: {"n": 0, "wins": 0, "sum": 0.0})
        mp.setattr(N, "NotificationService", lambda db: type("S", (), {"send_system_alert": lambda self, **k: None})())
        mp.setattr(L, "live_params", lambda db, fam=None: {"ok": True, "why": ""})
        mp.setattr(L, "wait_params", lambda db: {"pct": 0.0, "hours": 72.0})             # Fix 573: 옛 즉시 진입 모드의 성질
        mp.setattr(L, "open_live", op)
        mp.setattr(L, "confirmed_coin", lambda db, sym: (True, ""))
        for m in sorted(runs):
            now[0] = t0 + m * 60_000
            LW.run_pump_flip_i4_live_once()
    syms = [s for s, _ in bought]
    assert len(syms) == len(set(syms))                                                       # ①
    if not redis_fail:                                     # ⑤ 남은 시도 표식 = 실제로 주문을 시도한 (갈래, 종목) 그대로 — 산 신호를 다른 갈래가 헛돌며 건드리지 않는다
        br = {"pump_flip": "pumpflipnow", "pump_flipg2": "pumpflip", "pump_flipi4x": "pumpflipi4"}
        marks = {(k.split(":")[2], k.split(":")[3]) for k in red.d if k.startswith("pumpflipi4:try:")}
        assert marks == {(br[f], x) for x, f, _ in tried}
    pairs = [(s, f) for s, f, _ in tried]
    assert len(pairs) == len(set(pairs))                                                     # ②
    for s, f in bought:                                                                      # ③
        t_buy = next(t for x, g, t in tried if (x, g) == (s, f))
        assert not [1 for x, g, t in tried if x == s and g != f and t > t_buy]
    for i, (modes, m_now, _, rf) in enumerate(sigs):                                         # ④
        s = f"S{i}"
        if not redis_fail and "shadow" in modes and "pump_flip" not in rf and any(0 <= r - m_now <= 30 for r in runs):
            assert (s, "pump_flip") in bought
