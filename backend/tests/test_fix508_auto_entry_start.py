"""Fix 508 — 자동 실주문 가족이 인스턴스를 만들고 1단계를 시작하지 않던 결함(#4665) 수정 시험."""
import ast
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from app.services import auto_entry_start as A
from app.services import pump_flip_live as L
from tests.test_fix501_pump_flip_live import EV, OK, FakeDB, _svc, created_si


@pytest.fixture(autouse=True)
def _primary_account_is_1(monkeypatch):
    """👥 다계정 2단계 — 펌프덤프 진입 계정 = 주 계정(가짜 DB 라 1 로 고정)."""
    from app.services import pump_dump_short_live as _pds
    monkeypatch.setattr(_pds, "_primary_id", lambda db: 1)

NOW = datetime(2026, 12, 2, 12, 1, tzinfo=timezone.utc)


class Exec:
    def __init__(self, fail=None):
        self.calls, self.fail = [], fail
        self.client = NS(get_position_risk=lambda symbol: [])

    def factory(self, db, acc):
        self.acc = acc
        return self

    def start_stage1(self, sid, force_market=False):
        self.calls.append((sid, force_market))
        if self.fail:
            raise self.fail


def test_open_live_starts_stage1_market(monkeypatch):
    monkeypatch.setattr(L, "_mainnet_account_id", lambda db: 3)
    ex = Exec()
    ok, why = L.open_live(FakeDB(), "XUSDT", EV, OK, svc_factory=_svc([]), active_fn=lambda db: [], now=NOW, price_now=100.5,
                          exec_factory=ex.factory)
    assert ok and why == "#42" and ex.calls == [(42, True)] and ex.acc == 3


def test_open_live_start_fail_no_order_stops(monkeypatch):
    monkeypatch.setattr(L, "_mainnet_account_id", lambda db: 3)
    monkeypatch.setattr(A, "order_sent", lambda db, sid: False)
    ok, why = L.open_live(FakeDB(), "XUSDT", EV, OK, svc_factory=_svc([]), active_fn=lambda db: [], now=NOW, price_now=100,
                          exec_factory=Exec(ValueError("[Fix310] 진입 차단")).factory)
    si = created_si[-1]
    assert ok is False and "멈춤" in why and "Fix310" in why
    assert si.status == "STOPPED" and si.is_archived is True and si.last_error_code == "PUMPFLIP_START_FAILED"


def test_open_live_start_fail_after_order_not_stopped(monkeypatch):
    monkeypatch.setattr(L, "_mainnet_account_id", lambda db: 3)
    monkeypatch.setattr(A, "order_sent", lambda db, sid: True)
    ok, why = L.open_live(FakeDB(), "XUSDT", EV, OK, svc_factory=_svc([]), active_fn=lambda db: [], now=NOW, price_now=100,
                          exec_factory=Exec(RuntimeError("timeout")).factory)
    si = created_si[-1]
    assert ok is True and "확인 필요" in why and getattr(si, "status", None) != "STOPPED"


def test_stop_skipped_when_position_qty():
    si = NS(id=9, current_position_qty=Decimal("5"), status="WAITING")
    A._stop_unstarted(FakeDB(), si, "X", "m")
    assert si.status == "WAITING"


def test_order_sent_failure_means_sent():
    class Bad:
        def execute(self, *a, **k):
            raise RuntimeError("db down")
    assert A.order_sent(Bad(), 1) is True


def test_pds_start_fail_skips(monkeypatch):
    from app.services import pump_dump_short_live as P
    from tests.test_fix477_pds_live import NOW as PNOW, _DB, _Svc, _cand, _p
    monkeypatch.setattr(A, "order_sent", lambda db, sid: False)
    _Svc.fail = {}
    class DB2(_DB):
        def refresh(self, x):
            pass
    st = P.open_positions(DB2(), [_cand("AUSDT")], _p(), svc_factory=_Svc, exec_factory=Exec(ValueError("kill")).factory,
                          active_fn=lambda db: [], now=PNOW)
    assert st["opened"] == [] and st["skipped"] == {"시작 실패 → 멈춤": 1}
    ex = Exec()
    st = P.open_positions(_DB(), [_cand("AUSDT")], _p(), svc_factory=_Svc, exec_factory=ex.factory, active_fn=lambda db: [], now=PNOW)
    assert [o["symbol"] for o in st["opened"]] == ["AUSDT"] and ex.calls and ex.calls[0][1] is True and ex.acc == 1


def test_every_auto_create_site_in_these_families_starts():
    """auto_pumpflip · auto_pds 를 만드는 모듈은 반드시 start_or_stop 을 부른다(정적 가드 — 같은 구멍 재발 방지)."""
    root = Path("app")
    for f in root.rglob("*.py"):
        src = f.read_text(encoding="utf-8")
        if "create_strategy_instance(" not in src:
            continue
        uses = ("auto_pumpflip" in src and "ENTRY_ORIGIN" in src) or 'entry_origin="auto_pds"' in src
        if uses and f.name != "auto_entry_start.py":
            assert "start_or_stop(" in src, f
    ast.parse(Path("app/services/auto_entry_start.py").read_text(encoding="utf-8"))


@pytest.fixture
def db_session():
    """strategy_instances · orders 두 표만 (JSONB 는 sqlite 에서 JSON 으로)."""
    from sqlalchemy import create_engine
    from sqlalchemy.dialects.postgresql import JSONB
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import sessionmaker
    from app.models.order import Order
    from app.models.strategy_instance import StrategyInstance as SI

    @compiles(JSONB, "sqlite")
    def _jsonb(t, c, **kw):   # noqa: ANN001
        return "JSON"
    eng = create_engine("sqlite+pysqlite:///:memory:", future=True)
    SI.__table__.metadata.create_all(eng, tables=[SI.__table__, Order.__table__])
    s = sessionmaker(bind=eng, future=True)()
    yield s
    s.close()


def _mk(db, **kw):
    from app.models.strategy_instance import StrategyInstance as SI
    base = dict(user_id=1, exchange_account_id=1, strategy_template_id=1, symbol_id=1, symbol="EVAAUSDT", side="LONG",
                start_price=Decimal("20"), leverage=2, total_capital=Decimal("100"), status="WAITING", entry_origin="auto_pumpflip",
                created_at=NOW - timedelta(minutes=30))
    base.update(kw)
    si = SI(**base)
    db.add(si)
    db.commit()
    return si


def test_find_unstarted(db_session):
    a = _mk(db_session)                                               # 30분 WAITING · 주문 0 → 잡힘
    _mk(db_session, created_at=NOW - timedelta(minutes=3))            # 아직 3분
    _mk(db_session, status="ACTIVE")                                  # 시작됨
    _mk(db_session, entry_origin="manual")                            # 사람 전략(예약·시작 대기) 은 안 봄
    _mk(db_session, is_archived=True)
    rows = A.find_unstarted(db_session, now=NOW)
    assert [r["id"] for r in rows] == [a.id]


def test_alert_once(db_session, monkeypatch):
    _mk(db_session)
    sent = []

    class N:
        def __init__(self, db):
            pass

        def send_system_alert(self, title, body):
            sent.append(body)
    import app.services.notification_service as NSV
    monkeypatch.setattr(NSV, "NotificationService", N)
    monkeypatch.setattr(A, "find_unstarted", lambda db: [{"id": 5, "symbol": "EVAAUSDT", "side": "LONG", "origin": "auto_pumpflip"}])

    class R:
        d = set()

        def set(self, k, v, nx=False, ex=None):
            if k in self.d:
                return None
            self.d.add(k)
            return True
    r = R()
    assert len(A.alert_unstarted(db_session, r)) == 1 and "#5 EVAAUSDT" in sent[0]
    assert A.alert_unstarted(db_session, r) == [] and len(sent) == 1


def test_pumpflip_template_rank_gate_exempt():
    """순위 게이트(상승·하락 50위)는 급등 정점 검증에 없던 조건 — 이 가족 템플릿은 면제(다른 가족은 그대로)."""
    from app.services import chg24_entry_gate as G
    from app.services.pump_flip_live import template_kwargs
    name = template_kwargs("EVAAUSDT", "LONG", 100.0, NOW)["name"]

    class DB:
        pass
    G_setting = G._setting
    try:
        G._setting = lambda db, k: None
        assert G._is_rank_exempt(DB(), name)[0] is True
        assert G._is_rank_exempt(DB(), "AUTO_BB_BREAK_X")[0] is False
    finally:
        G._setting = G_setting


def test_exchange_position_blocks_stop(monkeypatch):
    """응답 전 끊김: 주문 행은 없지만 거래소에 포지션이 있으면 멈추지 않는다(감사 치명 지적)."""
    monkeypatch.setattr(A, "order_sent", lambda db, sid: False)

    class Ex(Exec):
        def __init__(self, rows):
            super().__init__(TimeoutError("read timeout"))
            self.client = NS(get_position_risk=lambda symbol: rows)
    si = NS(id=1, symbol="XUSDT", side="LONG", current_position_qty=None, status="WAITING")
    res, _ = A.start_or_stop(FakeDB(), si, 3, code="PUMPFLIP_START_FAILED",
                             exec_factory=Ex([{"symbol": "XUSDT", "positionSide": "LONG", "positionAmt": "9.8"}]).factory)
    assert res == "unconfirmed" and si.status == "WAITING" and si.last_error_code == "PUMPFLIP_START_UNCONFIRMED"
    si2 = NS(id=2, symbol="XUSDT", side="LONG", current_position_qty=None, status="WAITING")
    res, _ = A.start_or_stop(FakeDB(), si2, 3, code="PUMPFLIP_START_FAILED",
                             exec_factory=Ex([{"symbol": "XUSDT", "positionSide": "SHORT", "positionAmt": "-5"}]).factory)
    assert res == "stopped" and si2.status == "STOPPED"                        # 반대 방향 포지션은 무관

    class Boom(Ex):
        def __init__(self):
            super().__init__([])
            self.client = NS(get_position_risk=lambda symbol: (_ for _ in ()).throw(RuntimeError("418")))
    si3 = NS(id=3, symbol="XUSDT", side="LONG", current_position_qty=None, status="WAITING")
    assert A.start_or_stop(FakeDB(), si3, 3, code="PUMPFLIP_START_FAILED", exec_factory=Boom().factory)[0] == "unconfirmed"


def test_executor_build_failure_stops(monkeypatch):
    monkeypatch.setattr(A, "order_sent", lambda db, sid: False)

    def bad(db, acc):
        raise ValueError("계정 없음")
    si = NS(id=4, symbol="XUSDT", side="LONG", current_position_qty=None, status="WAITING")
    assert A.start_or_stop(FakeDB(), si, 3, code="C_FAILED", exec_factory=bad)[0] == "stopped" and si.status == "STOPPED"
