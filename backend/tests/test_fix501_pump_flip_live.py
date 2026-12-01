"""Fix 501 — 급등 정점 SHORT·돌파 LONG 실주문 경로 (기본 꺼짐 · 사장님이 증거금·손실 한도를 넣어야 나감)."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.services import pump_flip_live as L

NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)


class FakeSettings:
    def __init__(self, d):
        self.d = d

    def get(self, k):
        return self.d.get(k)


@pytest.fixture
def settings(monkeypatch):
    store = {}
    monkeypatch.setattr(L, "_s", lambda db, k: store.get(k))
    return store


def test_live_params_fail_closed(settings):
    assert L.live_params(None)["ok"] is False                       # 아무것도 없음 = 그림자
    settings.update({"pumpflip_mode": "on"})
    p = L.live_params(None)
    assert p["ok"] is False and "pumpflip_margin_usdt" in p["why"] and "pumpflip_loss_breaker_usdt" in p["why"]
    settings.update({"pumpflip_margin_usdt": "0", "pumpflip_loss_breaker_usdt": "150"})
    assert L.live_params(None)["ok"] is False                       # 0 = 실주문 안 함
    settings.update({"pumpflip_margin_usdt": "99999"})
    assert L.live_params(None)["ok"] is False                       # 오타 상한
    settings.update({"pumpflip_margin_usdt": "100"})
    p = L.live_params(None)
    assert p["ok"] and p["margin"] == 100 and p["max_concurrent"] == L.MAXC_DEFAULT
    settings.update({"pumpflip_mode": "shadow"})
    assert L.live_params(None)["ok"] is False


def test_order_numbers():
    s = L.order_numbers({"side": "SHORT", "price": 100, "sl": 120, "tp": 87.5})
    assert s == {"side": "SHORT", "sl_roi": 40.0, "tp_roi": 25.0}
    lg = L.order_numbers({"side": "LONG", "price": 100, "sl": 85, "tp": 125})
    assert lg == {"side": "LONG", "sl_roi": 30.0, "tp_roi": 50.0}
    for bad in ({"side": "SHORT", "price": 100, "sl": 90, "tp": 87.5}, {"side": "X", "price": 1, "sl": 1, "tp": 1},
                {"side": "LONG", "price": 0, "sl": 1, "tp": 2}, {"side": "SHORT", "price": 100, "sl": 160, "tp": 87.5}):
        with pytest.raises(ValueError):
            L.order_numbers(bad)


def test_template_full_tp1_and_all_levels_set():
    kw = L.template_kwargs("XUSDT", "SHORT", 100, 25.0, NOW)
    assert kw["leverage"] == 2 and kw["stages_config"]["stages_count"] == 1 and kw["total_capital"] == Decimal("100")
    assert kw["tp1_qty_ratio"] == Decimal("100") and all(kw[f"tp{n}_qty_ratio"] == 0 for n in range(2, 21))
    assert all(kw[f"tp{n}_percent"] is not None for n in range(1, 21))   # v127 안전망이 TP1 100% 를 25% 로 바꾸지 않게
    assert kw["tp1_percent"] == Decimal("25.0") and kw["strategy_type"] == "pump_flip"


class FakeSI(SimpleNamespace):
    pass


class FakeDB:
    def __init__(self):
        self.added, self.commits, self.rollbacks = [], 0, 0

    def add(self, x):
        self.added.append(x)

    def flush(self):
        for x in self.added:
            x.id = 7

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def refresh(self, x):
        pass


def _svc(created):
    class Svc:
        def __init__(self, db):
            pass

        def create_strategy_instance(self, **kw):
            created.append(kw)
            return FakeSI(id=42, symbol=kw["symbol"], current_position_qty=None)
    return Svc


EV = {"type": "open", "side": "SHORT", "price": 100.0, "sl": 120.0, "tp": 87.5, "t": 1, "sig_t": 0}
OK = {"ok": True, "margin": 100.0, "loss_limit": 150.0, "max_concurrent": 2, "why": ""}


def test_open_live_creates_and_tags(monkeypatch):
    monkeypatch.setattr(L, "_mainnet_account_id", lambda db: 3)
    created, db = [], FakeDB()
    ok, why = L.open_live(db, "XUSDT", EV, OK, svc_factory=_svc(created), active_fn=lambda db: [], now=NOW, price_now=101.0)
    assert ok and why == "#42"
    kw = created[0]
    assert kw["entry_origin"] == "auto_pumpflip" and kw["leverage_override"] == 2 and kw["exchange_account_id"] == 3


def test_open_live_refuses(monkeypatch):
    monkeypatch.setattr(L, "_mainnet_account_id", lambda db: 3)
    created = []
    assert L.open_live(FakeDB(), "XUSDT", EV, {"ok": False, "why": "모드 on 아님"}, svc_factory=_svc(created), price_now=100)[0] is False
    busy = [FakeSI(symbol="XUSDT")]
    assert L.open_live(FakeDB(), "XUSDT", EV, OK, svc_factory=_svc(created), active_fn=lambda db: busy, price_now=100)[1] == "이미 보유"
    full = [FakeSI(symbol="A"), FakeSI(symbol="B")]
    assert "동시 상한" in L.open_live(FakeDB(), "XUSDT", EV, OK, svc_factory=_svc(created), active_fn=lambda db: full, price_now=100)[1]
    assert L.open_live(FakeDB(), "XUSDT", EV, OK, svc_factory=_svc(created), active_fn=lambda db: [], price_now=None)[1] == "현재가 없음"
    assert "움직임" in L.open_live(FakeDB(), "XUSDT", EV, OK, svc_factory=_svc(created), active_fn=lambda db: [], price_now=104)[1]
    assert created == []

    class Gate:
        def __init__(self, db):
            pass

        def create_strategy_instance(self, **kw):
            raise ValueError("⛔ 자동매매 중단 중")
    db = FakeDB()
    ok, why = L.open_live(db, "XUSDT", EV, OK, svc_factory=Gate, active_fn=lambda db: [], price_now=100)
    assert ok is False and db.rollbacks >= 1


def test_expire_once_only_past_hold():
    closed = []
    old = FakeSI(id=1, symbol="A", current_position_qty=Decimal("-5"),
                 entry_signal_meta={"hold_until": (NOW - timedelta(minutes=1)).isoformat()})
    new = FakeSI(id=2, symbol="B", current_position_qty=Decimal("-5"),
                 entry_signal_meta={"hold_until": (NOW + timedelta(days=1)).isoformat()})
    flat = FakeSI(id=3, symbol="C", current_position_qty=None, entry_signal_meta={"hold_until": (NOW - timedelta(days=1)).isoformat()})
    n = L.expire_once(FakeDB(), now=NOW, close_fn=lambda db, si: closed.append(si.id), active_fn=lambda db: [old, new, flat])
    assert n == 1 and closed == [1]


def test_family_chart_gate_and_control_room():
    from app.services import auto_family_registry as R
    fam = R.family_for(strategy_type="pump_flip", template_name="PUMPFLIP_X_SHORT_1", entry_origin="auto_pumpflip")
    assert fam is not None and fam.key == "pumpflip"
    from app.services import chart_gate_live as G
    assert G.FAMILY_DEFAULT["pumpflip"] == "off"
    from app.services import auto_control as AC
    panels = [pn for pn in AC.panels() if pn.fam == "pumpflip"] if hasattr(AC, "panels") else []
    if panels:
        keys = {c.key for c in panels[0].ctls} | {panels[0].gate.key}
        assert {"pumpflip_mode", "pumpflip_margin_usdt", "pumpflip_loss_breaker_usdt", "pumpflip_max_concurrent"} <= keys


def test_expiry_fallback_and_naive_dates():
    started = NOW - timedelta(days=11)
    assert L.expired({}, NOW, started) is True                       # 기한 정보 없음 → 시작 + 10일
    assert L.expired({"hold_until": "garbage"}, NOW, NOW) is False
    assert L.expired({"hold_until": "2026-12-14T00:00:00"}, NOW) is True   # 시간대 없는 문자열도 UTC 로
    assert L.expired(None, NOW, None) is False


def test_loss_breaker_key_matches_setting():
    from app.services import family_loss_breaker as B
    assert B.usdt_key_for("pumpflip") == L.S_LOSS
