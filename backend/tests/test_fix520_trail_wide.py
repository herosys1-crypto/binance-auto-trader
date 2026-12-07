"""Fix 520 — 트레일링 넓히기 그림자 기록 워커."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.workers import trail_wide_shadow_worker as T

M15 = T.M15


def B(t, o, h, l, c):
    return {"t": t, "o": o, "h": h, "l": l, "c": c}


def test_advance_hand_calc_long_short_gap():
    v = {"pk": 100.0, "out": None, "out_t": None}
    bars = [B(0, 100, 110, 99, 108), B(1, 108, 120, 112, 118), B(2, 118, 119, 107, 110)]
    out = T.advance(v, bars, 1, 0.10)                       # 고점 120 → stop 108 → 3번째 봉 저가 107 에서 108 청산
    assert out["out"] == pytest.approx(108) and out["out_t"] == 2 and out["pk"] == 120
    gap = T.advance({"pk": 120.0, "out": None, "out_t": None}, [B(5, 100, 101, 95, 96)], 1, 0.10)
    assert gap["out"] == 100                                 # 시가가 이미 stop(108) 아래 → 시가
    s = T.advance({"pk": 100.0, "out": None, "out_t": None}, [B(0, 100, 101, 90, 92), B(1, 92, 99.5, 91, 99)], -1, 0.08)
    assert s["out"] == pytest.approx(97.2) and s["out_t"] == 1  # SHORT 저점 90 → stop 97.2
    assert T.advance(out, [B(9, 1, 1, 1, 1)], 1, 0.1) == out     # 닫힌 뒤엔 그대로


def test_parse_settings():
    assert T.parse_widths(None) == [5, 10, 15, 20] and T.parse_widths("30,abc,0,60,7,7") == [7, 30]
    assert T.parse_days("3") == 3 and T.parse_days("99") == 7 and T.parse_days("x") == 7


@pytest.fixture()
def env(monkeypatch):
    from sqlalchemy import BigInteger, create_engine
    from sqlalchemy.dialects.postgresql import JSONB
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import sessionmaker
    from app.models.notification import Notification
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
    for Tb in (StrategyInstance, Notification, SystemSetting):
        Tb.__table__.create(eng)
    SL = sessionmaker(eng, future=True)
    t0 = 1_796_569_449_000
    st = {"now": t0 + 3 * 3_600_000, "ban": 0, "calls": 0, "sent": [], "fail": False, "price": 0.0946}
    with SL() as db:
        db.add(StrategyInstance(id=4527, user_id=1, exchange_account_id=1, strategy_template_id=1, symbol_id=1, symbol="POWERUSDT",
                                side="LONG", start_price=Decimal("0.18"), leverage=2, total_capital=Decimal("100"), current_stage=5,
                                avg_entry_price=Decimal("0.0794"), current_position_qty=Decimal("0"), status="COMPLETED"))
        db.add(Notification(id=11, strategy_instance_id=4527, channel="TELEGRAM", title="✅ [TRAILING_TP 익절 체결] POWERUSDT LONG 📈",
                            body="📌 종목 : POWERUSDT\n💵 청산 단가 : 0.094646\n📤 청산 수량 : 65,505.00\n",
                            send_status="SENT", sent_at=datetime.fromtimestamp(t0 / 1000, timezone.utc),
                            created_at=datetime.fromtimestamp(t0 / 1000, timezone.utc)))
        db.commit()

    def klines(symbol, interval, limit, start_time=None, end_time=None):
        st["calls"] += 1
        step = M15 if interval == "15m" else 3_600_000
        out, t = [], (start_time // step) * step
        while len(out) < limit and t + step <= st["now"] + step:
            p = st["price"](t) if callable(st["price"]) else st["price"]
            out.append([t, p, p * 1.001, p * 0.999, p, 0, 0, 1000.0 if t < t0 // 3_600_000 * 3_600_000 - 3_600_000 else 50_000.0])
            t += step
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
            st["sent"].append(body)
            return type("N", (), {"send_status": "FAILED" if st["fail"] else "SENT"})()
    monkeypatch.setattr(T, "SessionLocal", SL)
    monkeypatch.setattr(C, "BinanceClient", BC)
    monkeypatch.setattr(C, "get_ip_ban_remaining_sec", lambda: st["ban"])
    monkeypatch.setattr(W, "_now_ms", lambda: st["now"])
    monkeypatch.setattr("app.core.redis_client.get_redis_client", lambda: R())
    monkeypatch.setattr("app.services.notification_service.NotificationService", NS)
    return st, store, sets, lists, SL, t0


def test_worker_track_once_then_close_on_drop(env):
    st, store, sets, lists, SL, t0 = env
    s1 = T.run_trail_wide_once()
    assert s1["new"] == 1 and sets["trailwide:open"] == {"11"} and store["trailwide:cursor"] == "11"
    tr = json.loads(store["trailwide:track:11"])
    assert tr["surge"] == 50.0 and tr["v"]["10"]["pk"] == pytest.approx(0.094646 * 1.025) and tr["v"]["10"]["out"] is None
    s2 = T.run_trail_wide_once()
    assert s2["new"] == 0                                           # 같은 알림 두 번 추적 금지
    st["price"] = lambda t: 0.20 if t < t0 + 6 * 3_600_000 else 0.10   # 급등 0.20 → 0.10 폭락
    st["now"] = t0 + 9 * 3_600_000
    st["fail"] = True
    T.run_trail_wide_once()
    assert len(st["sent"]) == 1 and "11" in sets["trailwide:open"]  # 발송 실패 → 완료 처리 안 함
    st["fail"] = False
    s4 = T.run_trail_wide_once()
    assert s4["done"] == 1 and sets["trailwide:open"] == set() and len(lists["trailwide:done"]) == 1
    body = st["sent"][-1]
    assert "#4527 POWERUSDT LONG" in body and "고점 −10%" in body and "주문" not in body.split("\n")[0]
    done = json.loads(lists["trailwide:done"][0])
    assert done["v"]["10"]["out"] == pytest.approx(0.10)                # 0.20→0.10 갭 하락 = 시가 청산
    assert done["v"]["10"]["pk"] == pytest.approx(0.20 * 1.001)


def test_worker_expiry_ban_off(env):
    st, store, sets, lists, SL, t0 = env
    st["ban"] = 30
    assert T.run_trail_wide_once()["skipped"] == "ip_ban" and st["calls"] == 0
    st["ban"] = 0
    T.run_trail_wide_once()
    st["now"] = t0 + 8 * 86_400_000                                   # 7일 지남 → 남은 폭 마지막 종가로 닫음
    s = T.run_trail_wide_once()
    assert s["done"] == 1 and "만료" in st["sent"][-1]
    from app.models.system_setting import SystemSetting
    with SL() as db:
        db.add(SystemSetting(key="trailwide_mode", value="off"))
        db.commit()
    c = st["calls"]
    assert T.run_trail_wide_once()["skipped"] == "off" and st["calls"] == c


def test_fetch_failure_still_expires(env, monkeypatch):
    st, store, sets, lists, SL, t0 = env
    T.run_trail_wide_once()
    import app.integrations.binance.client as C

    class Broken:
        def __init__(self, **kw):
            pass

        def get_klines(self, **kw):
            raise RuntimeError("400 invalid symbol")
    monkeypatch.setattr(C, "BinanceClient", Broken)
    st["now"] = t0 + 8 * 86_400_000
    s = T.run_trail_wide_once()
    assert s["done"] == 1 and sets["trailwide:open"] == set() and "만료" in st["sent"][-1]
