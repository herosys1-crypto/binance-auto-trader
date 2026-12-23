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
    settings.update({"pumpflip_margin_usdt": "15001"})
    assert L.live_params(None)["ok"] is False                       # 오타 상한 (최대 15,000)
    settings.update({"pumpflip_margin_usdt": "15000"})
    assert L.live_params(None)["ok"] is True
    settings.update({"pumpflip_margin_usdt": "100"})
    p = L.live_params(None)
    assert p["ok"] and p["margin"] == 100 and p["max_concurrent"] == L.MAXC_DEFAULT
    settings.update({"pumpflip_mode": "shadow"})
    assert L.live_params(None)["ok"] is False


def test_order_numbers():          # 2배 사다리 = Fix 547 부터 4hx 만 (1번은 test_fix547)
    from functools import partial
    f = partial(L.order_numbers, fam=L.FAM_4HX)
    s = f({"side": "SHORT", "price": 100, "sl": 120, "tp": 87.5})
    assert s == {"side": "SHORT", "sl_roi": 40.0, "tp_roi": 25.0}
    lg = f({"side": "LONG", "price": 100, "sl": 85, "tp": 125})
    assert lg == {"side": "LONG", "sl_roi": 30.0, "tp_roi": 50.0}
    for bad in ({"side": "SHORT", "price": 100, "sl": 90, "tp": 87.5}, {"side": "X", "price": 1, "sl": 1, "tp": 1},
                {"side": "LONG", "price": 0, "sl": 1, "tp": 2}, {"side": "SHORT", "price": 100, "sl": 160, "tp": 87.5}):
        with pytest.raises(ValueError):
            f(bad)


def test_template_uses_instance_ladder():
    """익절 = 사장님 수동 전략과 같은 사다리 (TP1~5 = 10/15/20/25/30 · 25%씩 · TP6~ 자동 연장)."""
    kw = L.template_kwargs("XUSDT", "SHORT", 100, NOW, L.FAM_4HX)
    assert kw["leverage"] == 2 and kw["stages_config"]["stages_count"] == 1 and kw["total_capital"] == Decimal("100")
    assert [kw[f"tp{n}_percent"] for n in range(1, 6)] == [Decimal(str(v)) for v in (10, 15, 20, 25, 30)]
    assert all(kw[f"tp{n}_qty_ratio"] == Decimal("25") for n in range(1, 5))
    assert "tp6_percent" not in kw and kw["strategy_type"] == "pump_flip4hx"
    assert L.TP_START_ROI == 25.0 and L.TRAIL_RETRACE == 5.0   # 기본 = 지금 그대로 · 35·15 는 설정 키로(사장님 12/09 「차후에 진행여부를 정하자」)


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


created_si: list = []


def _svc(created):
    class Svc:
        def __init__(self, db):
            pass

        def create_strategy_instance(self, **kw):
            si = FakeSI(id=42, symbol=kw["symbol"], current_position_qty=None)
            created.append(kw)
            created_si.append(si)
            return si
    return Svc


EV = {"type": "open", "side": "SHORT", "price": 100.0, "sl": 120.0, "tp": 87.5, "t": 1, "sig_t": 0}
OK = {"ok": True, "margin": 100.0, "loss_limit": 150.0, "max_concurrent": 2, "why": ""}


from types import SimpleNamespace as _NS508
_START_OK = lambda db, acc: _NS508(start_stage1=lambda sid, force_market=False: None)   # Fix 508: 시작 성공 가짜


def test_open_live_creates_and_tags(monkeypatch):
    monkeypatch.setattr(L, "_mainnet_account_id", lambda db: 3)
    created, db = [], FakeDB()
    ok, why = L.open_live(db, "XUSDT", EV, OK, svc_factory=_svc(created), active_fn=lambda db: [], now=NOW, price_now=101.0,
                          exec_factory=_START_OK)
    assert ok and why == "#42"
    kw = created[0]
    assert kw["entry_origin"] == "auto_pumpflip" and kw["leverage_override"] == 2 and kw["exchange_account_id"] == 3
    si = created_si[-1]
    assert si.tp1_pct_override == Decimal("25.0") and si.force_sl_roi_override == Decimal("40.0") and si.force_sl_enabled_override
    assert si.trailing_retrace_pct == Decimal("5.0")
    assert si.entry_signal == "pumpflip" and "hold_until" not in si.entry_signal_meta


def test_concurrent_cap_counts_symbols_not_copies(monkeypatch):
    """Fix 593: 본 계정 1 + 서브계정 복제 2 = 종목 1개 — 다른 종목은 들어가고, 같은 종목은 여전히 막힌다. 복제만 남아도 1개."""
    monkeypatch.setattr(L, "_mainnet_account_id", lambda db: 3)
    cap3 = dict(OK, max_concurrent=3)
    home = [FakeSI(symbol="HOME", copy_parent_id=None), FakeSI(symbol="HOME", copy_parent_id=1), FakeSI(symbol="HOME", copy_parent_id=1)]

    def go(sym, act):
        return L.open_live(FakeDB(), sym, EV, cap3, svc_factory=_svc([]), active_fn=lambda db: act, now=NOW, price_now=101.0,
                           exec_factory=_START_OK)
    assert go("XUSDT", home)[0]
    assert go("HOME", home)[1] == "이미 보유"
    assert go("HOME", home[1:])[1] == "이미 보유"
    three = home[1:] + [FakeSI(symbol="B"), FakeSI(symbol="C")]          # HOME 은 복제만 남음
    assert "동시 상한 3/3" in go("XUSDT", three)[1]
    assert go("XUSDT", three[:-1])[0]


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


def test_no_time_expiry():
    """사장님 「기간은 정하지 않아야 해」 — 기한 정리 함수가 없다."""
    assert not hasattr(L, "expire_once") and not hasattr(L, "HOLD")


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


def test_loss_breaker_key_matches_setting():
    from app.services import family_loss_breaker as B
    assert B.usdt_key_for("pumpflip") == L.S_LOSS


def test_pumpflip_panel_has_no_duplicate_controls():
    from app.services import auto_control as AC
    p = [x for x in AC.panels() if x.fam == "pumpflip"][0]
    keys = [c.key for c in p.ctls]
    assert len(keys) == len(set(keys)) and "pumpflip_loss_breaker_usdt" in keys and "pumpflip_margin_usdt" in keys


def test_fix503_defaults_three():
    """사장님 12/02 「3번으로」: 하루 최대·동시 보유 기본 3 (설정 칸이 비었을 때) · 다른 가족은 그대로 1."""
    from app.services import auto_family_registry as R
    from app.services import auto_control as AC
    assert L.MAXC_DEFAULT == 3
    orig = R._setting
    R._setting = lambda db, k: None
    try:
        assert R.daily_max(None, "pumpflip") == 3 and R.daily_max(None, "pds") == R.DEFAULT_DAILY_MAX
    finally:
        R._setting = orig
    wl = AC.whitelist()
    assert wl["daily_max_pumpflip"].default == "3" and wl["daily_max_pds"].default == "1"


@pytest.mark.parametrize("tp1,trail,exp", [
    (None, None, (25.0, 5.0)), ("35", "15", (35.0, 15.0)), ("abc", "", (25.0, 5.0)),
    ("0", "0", (25.0, 5.0)), ("301", "51", (25.0, 5.0)), ("nan", "inf", (25.0, 5.0)), ("5", "1", (5.0, 1.0)),
])
def test_exit_params_settings_and_defaults(monkeypatch, tp1, trail, exp):
    """기본 = 지금 그대로(25·5) · 설정 키가 범위(TP1 5~300 · 되돌림 1~50) 안이면 그 값(사장님이 35·15 로 켤 수 있음) · 이상하면 기본."""
    vals = {L.S_TP1: tp1, L.S_TRAIL: trail}
    monkeypatch.setattr(L, "_s", lambda db, k: vals.get(k))
    assert L.exit_params(object()) == exp


def test_exit_params_lookup_error_is_default(monkeypatch):
    def boom(db, k):
        raise RuntimeError("db down")
    monkeypatch.setattr(L, "_s", boom)
    assert L.exit_params(object()) == (25.0, 5.0)
