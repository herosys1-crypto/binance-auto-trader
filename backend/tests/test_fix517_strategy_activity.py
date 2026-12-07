"""Fix 517 — 전략 인스턴스 줄 아래 최근 텔레그램·진행 + 그림자 가족 진행 (읽기 전용)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.api.v1 import strategy_activity as SA


def test_parse_ids():
    assert SA.parse_ids("3,1,x,-2,3, 7 ,0") == [3, 1, 7]
    assert SA.parse_ids(None) == []
    assert len(SA.parse_ids(",".join(str(i) for i in range(1, 1000)))) == SA.MAX_IDS


def test_note_line_and_symbol_line():
    assert SA.note_line("\n\n첫 줄\n둘째\n셋째") == "첫 줄 · 둘째"
    assert SA.note_line("본문\n\n[send_error after 3 retries] boom") == "본문"
    assert len(SA.note_line("가" * 500)) == SA.LINE_MAX
    body = "🧭[관리·주의] SHORT AAAUSDT 점수 2/6\n🧪[관리·유리 추가] SHORT STRKUSDT 0.0608"
    assert SA.symbol_line(body, "STRKUSDT").startswith("🧪[관리·유리 추가]")
    assert SA.symbol_line(body, "ZZZUSDT") is None


def test_group_notes_keeps_latest_per_id():
    t = datetime(2026, 12, 7, tzinfo=timezone.utc)
    rows = [(5, "a", "x", t, "SENT"), (5, "b", "y", t - timedelta(minutes=1), "FAILED"), (5, "c", "z", t, "SENT"), (6, "d", "w", t, "SENT")]
    g = SA.group_notes(rows, per_id=2)
    assert [n["title"] for n in g[5]] == ["a", "b"] and g[5][1]["ok"] is False and g[6][0]["line"] == "w"


def test_shadow_section_sqlite(monkeypatch):
    from sqlalchemy import BigInteger, create_engine
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import Session
    from app.models.notification import Notification
    from app.models.pump_flip_trade import PumpFlipTrade

    @compiles(BigInteger, "sqlite")
    def _bi(t, c, **kw):   # noqa: ANN001
        return "INTEGER"
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    PumpFlipTrade.__table__.create(eng)
    Notification.__table__.create(eng)
    now = datetime.now(timezone.utc)
    board = {"rows": [{"mode": "shadow", "sym": "STRKUSDT", "side": "SHORT", "score": 2, "adv": -6.5, "parts": [True, True] + [False] * 4,
                       "zones": {"fav_add": 0.0618}}]}

    class R:
        def get(self, k):
            return json.dumps(board) if k == "pumpmgr:board" else None
    monkeypatch.setattr("app.core.redis_client.get_redis_client", lambda: R())
    with Session(eng) as db:
        for mode, ts in (("shadow", 100), ("pyr4h", 200), ("prepump", 300)):
            db.add(PumpFlipTrade(mode=mode, symbol="STRKUSDT" if mode != "prepump" else "POWERUSDT", side="SHORT" if mode != "prepump" else "LONG",
                                 signal_ts=100 if mode != "prepump" else 300, entry_ts=ts, entry_price=Decimal("0.065"), sl_price=Decimal("0.074"),
                                 tp_price=Decimal("0.057"), status="OPEN", opened_at=now))
        db.add(Notification(strategy_instance_id=None, channel="TELEGRAM", title="🧭 급등 정점 포지션 관리 (그림자 · 주문 없음)",
                            body="🧪[관리·유리 추가] SHORT STRKUSDT 0.0608", send_status="SENT", created_at=now))
        # Fix 521: 더 최근의 다른 가족(급등 초입 LONG) 알림이 같은 종목을 담아도 급등 정점 줄에 붙으면 안 된다
        db.add(Notification(strategy_instance_id=None, channel="TELEGRAM", title="🧪 장기 하락 뒤 급등 초입 LONG (그림자 · 주문 없음)",
                            body="🧪[그림자·바닥 LONG] 🟢 STRKUSDT 진입 0.06354", send_status="SENT", created_at=now + timedelta(seconds=5)))
        db.commit()
        res = SA.strategy_activity(ids=None, db=db, user_id=1)
    assert res["notes"] == {} and res["mgr"][0]["sym"] == "STRKUSDT"
    by = {r["symbol"]: r for r in res["shadow"]}
    assert set(by) == {"STRKUSDT", "POWERUSDT"}                                   # 추가 행은 1차 줄에 붙는다
    s = by["STRKUSDT"]
    assert s["fam"] == "급등 정점 4H" and s["kids"] == ["유리 추가 0.065"] and s["mgr"]["score"] == 2
    assert s["note"]["line"].startswith("🧪[관리·유리 추가]")
    assert by["POWERUSDT"]["fam"] == "급등 초입 LONG" and by["POWERUSDT"]["note"] is None


def test_router_registered_and_read_only():
    import inspect
    from app.api.router import api_router
    assert any(getattr(r, "path", "").endswith("/strategy-activity") for r in api_router.routes)
    src = inspect.getsource(SA)
    for bad in ("place_order", "execution_service", ".delete(", "db.add(", "commit()"):
        assert bad not in src


def test_symbol_line_ignores_send_error_tail():
    assert SA.symbol_line("본문 AAAUSDT\n\n[send_error after 3 retries] STRKUSDT boom", "STRKUSDT") is None


def test_notes_per_instance_not_starved(monkeypatch):
    """한 인스턴스 알림이 많아도 다른 인스턴스 최근 알림이 나온다 (pair 검토)."""
    from sqlalchemy import BigInteger, Column, Integer, MetaData, Table, create_engine
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import Session
    from app.models.notification import Notification

    @compiles(BigInteger, "sqlite")
    def _bi(t, c, **kw):   # noqa: ANN001
        return "INTEGER"
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    from app.models.pump_flip_trade import PumpFlipTrade
    Notification.__table__.create(eng)
    PumpFlipTrade.__table__.create(eng)
    md = MetaData()
    Table("strategy_instances", md, Column("id", Integer, primary_key=True), Column("user_id", Integer)).create(eng)
    with eng.begin() as c:
        c.exec_driver_sql("INSERT INTO strategy_instances (id, user_id) VALUES (1, 7), (2, 7), (3, 99)")

    class R:
        def get(self, k):
            return "[1, 2]"                                                   # 깨진 현황판 값 → 빈 현황판 (pair 검토)
    monkeypatch.setattr("app.core.redis_client.get_redis_client", lambda: R())
    now = datetime.now(timezone.utc)
    with Session(eng) as db:
        for k in range(50):
            db.add(Notification(strategy_instance_id=1, channel="TELEGRAM", title=f"n{k}", body="b", send_status="SENT", created_at=now - timedelta(seconds=k)))
        db.add(Notification(strategy_instance_id=2, channel="TELEGRAM", title="old", body="b", send_status="SENT", created_at=now - timedelta(days=1)))
        db.add(Notification(strategy_instance_id=3, channel="TELEGRAM", title="other user", body="b", send_status="SENT", created_at=now))
        db.commit()
        # strategy_instances 는 id·user_id 만 있는 표 — 본인 확인 쿼리는 이 두 열만 읽는다
        res = SA.strategy_activity(ids="1,2,3", db=db, user_id=7)
    assert [n["title"] for n in res["notes"]["1"]] == ["n0", "n1"]
    assert [n["title"] for n in res["notes"]["2"]] == ["old"]
    assert "3" not in res["notes"] and res["mgr"] == [] and res["shadow"] == []

