"""Fix 527 — 거래량 역방향 봉 청산 그림자 기록 워커."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.workers import vol_exit_shadow_worker as V

H = V.H1
CFG = {"mult": 3.0, "body_pct": 2.0, "loss_roi": 0.0}


def B(t, o, h, l, c, v=100.0):
    return {"t": t, "o": o, "h": h, "l": l, "c": c, "v": v}


def flat(n, t0=0, px=100.0, v=100.0):
    return [B(t0 + i * H, px, px * 1.001, px * 0.999, px, v) for i in range(n)]


def test_vol_signal_hand_calc():
    bars = flat(20) + [B(20 * H, 100, 104, 99.5, 103, 300)]     # 거래량 3배 · SHORT 불리 몸통 +3%
    s = V.vol_signal(bars, 20, "SHORT", 3, 2)
    assert s == {"t": 20 * H, "c": 103, "vmult": 3.0, "body": 3.0}
    assert V.vol_signal(bars, 20, "LONG", 3, 2) is None           # LONG 에겐 유리한 봉
    assert V.vol_signal(bars, 20, "SHORT", 3.01, 2) is None and V.vol_signal(bars, 20, "SHORT", 3, 3.01) is None
    assert V.vol_signal(bars, 19, "SHORT", 3, 2) is None           # 직전 20봉 없음
    z = flat(20, v=0) + [B(20 * H, 100, 104, 99, 103, 300)]
    assert V.vol_signal(z, 20, "SHORT", 3, 2) is None              # 평균 0
    o0 = flat(20) + [B(20 * H, 0, 1, 0, 1, 300)]
    assert V.vol_signal(o0, 20, "SHORT", 3, 2) is None             # 시가 0
    ln = flat(20) + [B(20 * H, 100, 100.2, 96, 97, 400)]
    assert V.vol_signal(ln, 20, "LONG", 3, 2)["body"] == 3.0


def test_roi_and_tp1():
    assert V.roi(110, 100, "LONG", 2) == pytest.approx(20) and V.roi(110, 100, "SHORT", 2) == pytest.approx(-20)
    assert V.tp1_price(100, "SHORT", 2) == pytest.approx(87.5) and V.tp1_price(100, "LONG", 2) == pytest.approx(112.5)
    assert V.tp1_reached([B(0, 100, 101, 87.5, 90)], 100, "SHORT", 2) and not V.tp1_reached([B(0, 100, 101, 87.6, 90)], 100, "SHORT", 2)


def _hist(entry_ts):
    return flat(21, entry_ts - 21 * H)          # 진입 전 21봉


def test_scan_second_bar_after_t_and_tp1_same_bar():
    E = 100 * H
    sig_bar = lambda t: B(t, 100, 104, 99.5, 103, 300)
    # 진입 봉(t=E) 자체 신호는 무시, 두 번째 봉부터
    bars = _hist(E) + [sig_bar(E)] + flat(1, E + H)
    assert V.scan(bars, E, 100, "SHORT", 2, CFG)["sig"] is None
    bars = _hist(E) + flat(1, E) + [sig_bar(E + H)]
    r = V.scan(bars, E, 100, "SHORT", 2, CFG)
    assert r["sig"]["t"] == E + H and r["sig"]["roi"] == pytest.approx(-6.0) and r["last_t"] == E + H
    assert V.scan(bars, E, 100, "SHORT", 2, CFG, after_t=E + H)["sig"] is None      # 본 봉은 다시 안 봄
    assert V.scan(bars, E, 100, "SHORT", 2, CFG, tp1_done=True)["sig"] is None
    # 진입 첫 봉에서 TP1 닿으면 끝
    bars = _hist(E) + [B(E, 100, 100, 87, 90)] + [sig_bar(E + H)]
    r = V.scan(bars, E, 100, "SHORT", 2, CFG)
    assert r["sig"] is None and r["tp1"] is True
    # 같은 봉에서 TP1 과 신호 → 신호 없음 (TP1 먼저)
    bars = _hist(E) + flat(1, E) + [B(E + H, 100, 104, 87, 103, 300)]
    assert V.scan(bars, E, 100, "SHORT", 2, CFG)["sig"] is None
    # 이익 중이면(ROI > −loss) 신호 없음
    bars = _hist(E) + flat(1, E, px=95) + [B(E + H, 95, 99, 94.5, 98, 300)]
    assert V.scan(bars, E, 100, "SHORT", 2, CFG)["sig"] is None


def test_outcomes():
    o = V.outcome_shadow({"side": "SHORT", "entry": 100, "px_sig": 103, "lev": 2}, 120)
    assert o == {"move_sig": -3.0, "move_act": -20.0, "roi_diff": 34.0}
    l = V.outcome_live({"side": "SHORT", "qty": -10, "avg": 100, "px_sig": 103, "realized_sig": 5}, -200)
    assert l == {"hyp": -25.0, "act": -200.0, "diff": 175.0}


def test_cfg_ranges():
    g = lambda d: (lambda k, dflt: d.get(k, dflt))
    assert V.cfg_from(g({})) == CFG
    assert V.cfg_from(g({"volexit_mult": "nan", "volexit_body_pct": "inf", "volexit_loss_roi": "99"})) == CFG
    assert V.cfg_from(g({"volexit_mult": "1", "volexit_body_pct": "abc", "volexit_loss_roi": "-1"})) == CFG
    assert V.cfg_from(g({"volexit_mult": "4", "volexit_body_pct": "1.5", "volexit_loss_roi": "10"})) == {"mult": 4.0, "body_pct": 1.5, "loss_roi": 10.0}


@pytest.fixture()
def env(monkeypatch):
    from sqlalchemy import BigInteger, create_engine
    from sqlalchemy.dialects.postgresql import JSONB
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import sessionmaker
    from app.models.pump_flip_trade import PumpFlipTrade
    from app.models.strategy_instance import StrategyInstance
    from app.models.system_setting import SystemSetting
    import app.integrations.binance.client as C
    from app.workers import pump_flip_worker as W

    @compiles(BigInteger, "sqlite")
    def _bi(t, c, **kw):   # noqa: ANN001
        return "INTEGER"

    @compiles(JSONB, "sqlite")
    def _jb(t, c, **kw):   # noqa: ANN001
        return "JSON"
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    for Tb in (PumpFlipTrade, StrategyInstance, SystemSetting):
        Tb.__table__.create(eng)
    SL = sessionmaker(eng, future=True)
    E = 1_796_400_000_000 // H * H
    st = {"now": E + 3 * H, "ban": 0, "calls": 0, "sent": [], "fail": False, "sig_at": E + H}
    dt = lambda ms: datetime.fromtimestamp(ms / 1000, timezone.utc)
    with SL() as db:
        db.add(PumpFlipTrade(id=7, mode="shadow4x", symbol="AAAUSDT", side="SHORT", signal_ts=E - 4 * H, entry_ts=E,
                             entry_price=Decimal("100"), sl_price=Decimal("120"), tp_price=Decimal("87.5"), status="OPEN", opened_at=dt(E)))
        db.add(PumpFlipTrade(id=8, mode="shadow1h", symbol="BBBUSDT", side="SHORT", signal_ts=E - 4 * H, entry_ts=E,
                             entry_price=Decimal("100"), sl_price=Decimal("120"), tp_price=Decimal("87.5"), status="OPEN", opened_at=dt(E)))
        db.add(StrategyInstance(id=4668, user_id=1, exchange_account_id=1, strategy_template_id=1, symbol_id=1, symbol="AAAUSDT",
                                side="SHORT", start_price=Decimal("100"), leverage=2, total_capital=Decimal("100"), current_stage=1,
                                avg_entry_price=Decimal("100"), current_position_qty=Decimal("-10"), realized_pnl=Decimal("0"),
                                status="STAGE1_OPEN", entry_signal="pumpflip", started_at=dt(E - 10)))
        db.commit()

    def klines(symbol, interval, limit, start_time=None, end_time=None):
        st["calls"] += 1
        out, t = [], start_time // H * H
        while len(out) < limit and t + H <= st["now"]:
            if t == st["sig_at"]:
                out.append([t, "100", "104", "99.5", "103", "300", 0, 0])
            else:
                out.append([t, "100", "100.1", "99.9", "100", "100", 0, 0])
            t += H
        return out

    class BC:
        def __init__(self, **kw):
            pass
        get_klines = staticmethod(klines)
    store: dict = {}
    sets: dict = {}
    lists: dict = {}

    class R:
        def get(self, k):
            return store.get(k)

        def set(self, k, v):
            store[k] = str(v)

        def setex(self, k, ttl, v):
            store[k] = v

        def sadd(self, k, v):
            sets.setdefault(k, set()).add(str(v))

        def srem(self, k, v):
            sets.setdefault(k, set()).discard(str(v))

        def smembers(self, k):
            return set(sets.get(k, set()))

        def lpush(self, k, v):
            lists.setdefault(k, []).insert(0, v)

        def ltrim(self, k, a, b):
            lists[k] = lists.get(k, [])[a:b + 1]

    class NS:
        def __init__(self, db):
            pass

        def send_system_alert(self, title, body):
            st["sent"].append((title, body))
            return type("N", (), {"send_status": "FAILED" if st["fail"] else "SENT"})()
    monkeypatch.setattr(V, "SessionLocal", SL)
    monkeypatch.setattr(C, "BinanceClient", BC)
    monkeypatch.setattr(C, "get_ip_ban_remaining_sec", lambda: st["ban"])
    monkeypatch.setattr(W, "_now_ms", lambda: st["now"])
    monkeypatch.setattr("app.core.redis_client.get_redis_client", lambda: R())
    monkeypatch.setattr("app.services.notification_service.NotificationService", NS)
    return st, store, sets, lists, SL, E


def test_worker_signal_once_then_result(env):
    from app.models.pump_flip_trade import PumpFlipTrade
    from app.models.strategy_instance import StrategyInstance
    st, store, sets, lists, SL, E = env
    st["fail"] = True
    s1 = V.run_volexit_once()
    assert s1["targets"] == 2 and s1["new"] == 2                 # shadow1h 는 대상 아님
    assert sets["volexit:open"] == {"s:7", "l:4668"}
    trk = json.loads(store["volexit:trk:s:7"])
    assert trk["px_sig"] == 103 and trk["t_sig"] == E + H and trk["notified"] is False
    lt = json.loads(store["volexit:trk:l:4668"])
    assert lt["qty"] == -10 and lt["avg"] == 100 and lt["realized_sig"] == 0
    st["fail"] = False
    st["now"] += H
    s2 = V.run_volexit_once()
    assert s2["new"] == 0 and json.loads(store["volexit:trk:s:7"])["notified"] is True   # 재발송 · 두 번 기록 안 함
    with SL() as db:
        before = db.get(PumpFlipTrade, 7).status
        t = db.get(PumpFlipTrade, 7); t.status, t.exit_price, t.exit_reason = "CLOSED", Decimal("120"), "손절"
        s = db.get(StrategyInstance, 4668); s.status, s.realized_pnl = "STOPPED", Decimal("-200")
        db.commit()
    assert before == "OPEN"
    st["sent"].clear()
    s3 = V.run_volexit_once()
    assert s3["done"] == 2 and sets["volexit:open"] == set() and len(lists["volexit:done"]) == 2
    bodies = "\n".join(b for _, b in st["sent"])
    assert "ROI 차 +34.0%p" in bodies and "차 +170.00" in bodies


def test_worker_no_signal_advances_state(env):
    st, store, sets, lists, SL, E = env
    st["sig_at"] = None                                            # 신호 없음
    V.run_volexit_once()
    assert sets.get("volexit:open", set()) == set()
    assert json.loads(store["volexit:st:s:7"])["last_t"] == E + 2 * H


def test_worker_never_resumes_after_tp1_state(env):
    """K3 속성의 전제(워커 계약): 상태에 tp1=True 가 저장되면 그 대상은 다시 scan 하지 않는다 → 신호 기록 없음."""
    st, store, sets, lists, SL, E = env
    store["volexit:st:s:7"] = json.dumps({"last_t": E, "tp1": True})
    store["volexit:st:l:4668"] = json.dumps({"last_t": E, "tp1": True})
    s = V.run_volexit_once()
    assert s["new"] == 0 and sets.get("volexit:open", set()) == set()
    assert "volexit:trk:s:7" not in store and "volexit:trk:l:4668" not in store


def test_worker_ip_ban_and_off(env):
    from app.models.system_setting import SystemSetting
    st, store, sets, lists, SL, E = env
    st["ban"] = 30
    assert V.run_volexit_once()["skipped"] == "ip_ban" and st["calls"] == 0
    st["ban"] = 0
    with SL() as db:
        db.add(SystemSetting(key="volexit_mode", value="off")); db.commit()
    assert V.run_volexit_once()["skipped"] == "off" and st["calls"] == 0 and store == {}


def test_worker_never_writes_db(env):
    from sqlalchemy import event
    st, store, sets, lists, SL, E = env
    writes = []
    import app.workers.vol_exit_shadow_worker as VV
    orig = VV.SessionLocal

    def wrapped():
        s = orig()
        event.listen(s, "before_flush", lambda *a: writes.append(1))
        return s
    VV.SessionLocal = wrapped
    try:
        V.run_volexit_once()
    finally:
        VV.SessionLocal = orig
    assert writes == []


def test_worker_result_kept_until_send_ok(env):
    from app.models.pump_flip_trade import PumpFlipTrade
    st, store, sets, lists, SL, E = env
    V.run_volexit_once()
    with SL() as db:
        t = db.get(PumpFlipTrade, 7); t.status, t.exit_price, t.exit_reason = "CLOSED", Decimal("90"), "익절"
        db.commit()
    st["fail"] = True
    V.run_volexit_once()
    assert "s:7" in sets["volexit:open"] and "volexit:done" not in lists        # 실패면 완료 처리 안 함
    st["fail"] = False
    V.run_volexit_once()
    assert "s:7" not in sets["volexit:open"] and json.loads(lists["volexit:done"][0])["out"]["roi_diff"] == -26.0


def test_fix538_scan_uses_instance_tp1():
    """Fix 538: 실주문 인스턴스의 「TP1 전」 창은 그 인스턴스 TP1 — 35 면 ROI 30 에 닿아도 아직 TP1 전."""
    import app.workers.vol_exit_shadow_worker as VX
    e = 100.0
    # SHORT 레버 2: ROI 30 = 가격 −15% → 85. 첫 봉 저가 85
    bars = [{"t": 0, "o": 100, "h": 100, "l": 85.0, "c": 90, "v": 1}]
    assert VX.scan(bars, 0, e, "SHORT", 2, {"mult": 3, "body": 2, "loss_roi": 0}, tp1_roi=25.0)["tp1"] is True
    assert VX.scan(bars, 0, e, "SHORT", 2, {"mult": 3, "body": 2, "loss_roi": 0}, tp1_roi=35.0)["tp1"] is False
