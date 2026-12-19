"""Fix 526 — 급등 정점 4H 완화(4hx) 실주문 경로 (자기 설정 칸 · 기본 SHORT 만 · 4H 와 같은 종목 함께 안 듦 · fail-closed)."""
import json
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.services import pump_flip_live as L
from tests.test_fix501_pump_flip_live import EV, FakeDB, FakeSI, _START_OK, _svc, created_si

NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)
F = L.FAM_4HX
OK4X = {"ok": True, "margin": 100.0, "loss_limit": 150.0, "max_concurrent": 2, "why": "", "fam": F.key, "sides": "SHORT"}


@pytest.fixture
def settings(monkeypatch):
    store = {}
    monkeypatch.setattr(L, "_s", lambda db, k: store.get(k))
    return store


def test_4hx_live_params_own_keys_fail_closed(settings):
    settings.update({"pumpflip_mode": "on", "pumpflip_margin_usdt": "100", "pumpflip_loss_breaker_usdt": "150"})
    assert L.live_params(None)["ok"] is True
    p = L.live_params(None, F)                                     # 4H 칸이 채워져도 4hx 는 자기 칸만 본다
    assert p["ok"] is False and "pumpflip4hx_margin_usdt" in p["why"] and "pumpflip4hx_loss_breaker_usdt" in p["why"]
    settings.update({"pumpflip4hx_mode": "on", "pumpflip4hx_margin_usdt": "100"})
    assert L.live_params(None, F)["ok"] is False                   # 손실 한도 없음
    settings.update({"pumpflip4hx_loss_breaker_usdt": "150"})
    p = L.live_params(None, F)
    assert p["ok"] and p["fam"] == "pumpflip4hx" and p["sides"] == "SHORT" and p["max_concurrent"] == 3
    for raw, want in (("long", "LONG"), ("BOTH", "BOTH"), ("x", "SHORT"), ("", "SHORT")):
        settings["pumpflip4hx_sides"] = raw
        assert L.live_params(None, F)["sides"] == want            # 이상한 값 = 기본 SHORT
    settings["pumpflip4hx_mode"] = "shadow"
    assert L.live_params(None, F)["ok"] is False
    assert L.live_params(None)["sides"] == "SHORT"                 # Fix 547: 1번도 SHORT 만


def test_4hx_open_tags_own_family(monkeypatch):
    monkeypatch.setattr(L, "_mainnet_account_id", lambda db: 3)
    created = []
    ok, why = L.open_live(FakeDB(), "XUSDT", EV, OK4X, svc_factory=_svc(created), active_fn=lambda db: [], now=NOW,
                          price_now=100.5, exec_factory=_START_OK, fam=F)
    assert ok, why
    assert created[0]["entry_origin"] == "auto_pumpflip4hx" and len("auto_pumpflip4hx") <= 20
    si = created_si[-1]
    assert si.entry_signal == "pumpflip4hx" and si.entry_signal_meta["fam"] == "pumpflip4hx" and si.entry_signal_meta["fix"] == "Fix526"
    assert si.force_sl_roi_override == Decimal("40.0") and si.tp1_pct_override == Decimal("25.0") and si.trailing_retrace_pct == Decimal("5.0")
    kw = L.template_kwargs("XUSDT", "SHORT", 100, NOW, F)
    assert kw["strategy_type"] == "pump_flip4hx" and kw["name"].startswith("PUMPFLIP4HX_XUSDT_SHORT_") and len(kw["name"]) <= 120


def test_4hx_refuses_side_cross_family_and_mismatch(monkeypatch):
    monkeypatch.setattr(L, "_mainnet_account_id", lambda db: 3)
    created = []
    lv = dict(EV, side="LONG", sl=85.0, tp=125.0)
    assert "실주문 방향" in L.open_live(FakeDB(), "XUSDT", lv, OK4X, svc_factory=_svc(created), active_fn=lambda db: [], price_now=100, fam=F)[1]
    held_by_4h = [FakeSI(symbol="XUSDT", entry_signal="pumpflip")]
    assert L.open_live(FakeDB(), "XUSDT", EV, OK4X, svc_factory=_svc(created), active_fn=lambda db: held_by_4h, price_now=100, fam=F)[1] == "이미 보유"
    held_by_4hx = [FakeSI(symbol="XUSDT", entry_signal="pumpflip4hx")]   # 반대로 4H 도 4hx 가 든 종목은 안 산다
    assert L.open_live(FakeDB(), "XUSDT", EV, dict(OK4X, fam="pumpflip", sides="BOTH"), svc_factory=_svc(created),
                       active_fn=lambda db: held_by_4hx, price_now=100)[1] == "이미 보유"
    assert "불일치" in L.open_live(FakeDB(), "XUSDT", EV, dict(OK4X, fam="pumpflip"), svc_factory=_svc(created),
                                 active_fn=lambda db: [], price_now=100, fam=F)[1]
    assert created == []


def test_concurrent_cap_counts_own_family_only(monkeypatch):
    monkeypatch.setattr(L, "_mainnet_account_id", lambda db: 3)
    created = []
    four_h = [FakeSI(symbol="A", entry_signal="pumpflip"), FakeSI(symbol="B", entry_signal="pumpflip")]
    ok, _ = L.open_live(FakeDB(), "XUSDT", EV, OK4X, svc_factory=_svc(created), active_fn=lambda db: four_h, now=NOW,
                        price_now=100, exec_factory=_START_OK, fam=F)
    assert ok                                                       # 4H 2개는 4hx 상한(2)에 안 센다
    mine = [FakeSI(symbol="A", entry_signal="pumpflip4hx"), FakeSI(symbol="B", entry_signal="pumpflip4hx")]
    assert "동시 상한 2/2" in L.open_live(FakeDB(), "YUSDT", EV, OK4X, svc_factory=_svc(created), active_fn=lambda db: mine,
                                       price_now=100, fam=F)[1]


def test_registry_halt_gate_and_control_room(monkeypatch):
    from app.services import auto_family_registry as R
    from app.services import auto_trading_halt as H
    from app.services import chart_gate_live as G
    from app.services import auto_control as AC
    from app.services import family_loss_breaker as B
    from app.services import auto_entry_start as S
    assert R.family_for(strategy_type="pump_flip4hx", template_name="PUMPFLIP4HX_X", entry_origin="auto_pumpflip4hx").key == "pumpflip4hx"
    assert R.family_for(strategy_type="pump_flip", template_name="PUMPFLIP_X", entry_origin="auto_pumpflip").key == "pumpflip"
    assert G.FAMILY_DEFAULT["pumpflip4hx"] == "off" and B.usdt_key_for("pumpflip4hx") == F.s_loss
    assert "auto_pumpflip4hx" in S.WATCH_ORIGINS
    orig = R._setting
    R._setting = lambda db, k: None
    try:
        assert R.daily_max(None, "pumpflip4hx") == 3
    finally:
        R._setting = orig
    ready = {"pumpflip": True, "pumpflip4hx": False}
    monkeypatch.setattr(L, "live_params", lambda db, fam=L.FAM_4H: {"ok": ready[fam.key]})
    assert H.family_exempt(None, "auto_pumpflip") is True
    assert H.family_exempt(None, "auto_pumpflip4hx") is False       # 4H 준비가 4hx 를 통과시키지 않는다
    ready["pumpflip4hx"] = True
    assert H.family_exempt(None, "auto_pumpflip4hx", "pumpflip4hx") is True
    assert H.family_exempt(None, "auto_pumpflip4hx", "pumpflip") is False   # 출처·표식 다른 가족 = 막음
    p = [x for x in AC.panels() if x.fam == "pumpflip4hx"][0]
    keys = [c.key for c in p.ctls] + [p.gate.key]
    assert len(keys) == len(set(keys))
    assert {"pumpflip4hx_mode", "pumpflip4hx_margin_usdt", "pumpflip4hx_max_concurrent", "pumpflip4hx_sides",
            "pumpflip4hx_loss_breaker_usdt"} <= set(keys)


def test_tf_worker_opens_live_only_when_ready(monkeypatch):
    """4hx 가족 on + 준비됨 = open_live (fam=4hx) · 준비 안 됨 = 호출 없음(그림자)."""
    from app.workers import pump_flip_tf_worker as T
    from app.workers import pump_flip_worker as W
    from tests.test_fix509_pump_flip_tf import _env
    calls, opened = [], []
    r, _rec = _env(monkeypatch, 1_760_000_000_000, {}, calls, mode="on")
    ev = {"type": "open", "side": "SHORT", "price": 100.0, "sl": 120.0, "tp": 87.5, "t": 1_760_000_000_000 - 6 * 60_000, "sig_t": 0}
    r.set("pumpflip:arm:XUSDT", "1")
    monkeypatch.setattr(T, "process_symbol", lambda sym, st, fetch, now, p, fam: (st, [ev]))
    monkeypatch.setattr(W, "_last_price", lambda bc, sym: 100.0)
    monkeypatch.setattr(L, "open_live", lambda db, sym, e, live, price_now=None, fam=None: opened.append((sym, fam.key, live["ok"])) or (True, "#1"))
    monkeypatch.setattr(L, "live_params", lambda db, fam=L.FAM_4H: {"ok": False, "why": "증거금 없음"})
    stat = T.run_family("4hx")
    assert opened == [] and stat["live"] == "증거금 없음"
    monkeypatch.setattr(L, "live_params", lambda db, fam=L.FAM_4H: {"ok": fam.key == "pumpflip4hx", "why": ""})
    r.delete("pumpflip4hx:state:XUSDT")
    stat = T.run_family("4hx")
    assert opened == [("XUSDT", "pumpflip4hx", True)] and stat["live"] == "준비됨"
    opened.clear()
    ev["t"] -= 40 * 60_000                                          # 밀린 옛 사건은 쫓지 않는다
    T.run_family("4hx")
    assert opened == []
    assert json.loads(r.get("pumpflip4hx:last"))["fam"] == "4hx"


def test_open_lock_serializes_and_fails_closed():
    """4H·4hx 워커가 겹쳐도 보유 확인→생성은 한 번에 하나 · 잠금 못 잡음/Redis 오류 = 주문 안 함 · 끝나면 풀림."""
    from tests.test_fix506_507_pump_flip_watch_retry import FakeRedis
    r = FakeRedis()
    calls = []
    assert L.with_open_lock(r, lambda: calls.append(1) or (True, "#1")) == (True, "#1")
    assert r.get(L.OPEN_LOCK_KEY) is None                                   # 풀림
    r.set(L.OPEN_LOCK_KEY, "other", nx=True, ex=90)                         # 다른 가족이 쥐고 있음
    clock = iter([0.0, 5.0, 70.0])
    ok, why = L.with_open_lock(r, lambda: calls.append(2) or (True, "#2"), sleep=lambda s: None, clock=lambda: next(clock))
    assert ok is False and "건너뜀" in why and calls == [1]
    assert r.get(L.OPEN_LOCK_KEY) == "other"                                # 남의 잠금은 안 지움

    class Broken:
        def set(self, *a, **k):
            raise ConnectionError("redis")
    ok, why = L.with_open_lock(Broken(), lambda: calls.append(3) or (True, "#3"))
    assert ok is False and "Redis" in why and calls == [1]

    def boom():
        raise RuntimeError("x")
    with pytest.raises(RuntimeError):
        L.with_open_lock(r2 := FakeRedis(), boom)
    assert r2.get(L.OPEN_LOCK_KEY) is None                                  # 예외여도 풀림


def test_both_workers_order_only_inside_lock():
    assert "open_live" not in open("app/workers/pump_flip_worker.py", encoding="utf-8").read()      # Fix 547: 신호 즉시 주문은 없앴다
    for path in ("app/workers/pump_flip_tf_worker.py",):
        src = open(path, encoding="utf-8").read()
        assert src.count("PL.open_live(") == 1 and "PL.with_open_lock(r, lambda: PL.open_live(" in src.replace("\r\n", "\n")
    src = open("app/workers/pump_flip_i4_live_worker.py", encoding="utf-8").read()     # Fix 544: 잠금 안 _order 한 곳
    assert src.count("PL.open_live(") == 1 and src.count("_order(") == 2 and "PL.with_open_lock(r, lambda: _order(db, bc, PL, sym, ev, fam))" in src


def test_4hx_refuses_untagged_params_and_only_workers_call_open_live(monkeypatch):
    """교차 감사: 가족 표식 없는 설정(옛 4H 모양)으로 4hx 주문 불가 · open_live 호출처는 세 워커(잠금 안)뿐."""
    import pathlib
    monkeypatch.setattr(L, "_mainnet_account_id", lambda db: 3)
    created = []
    untagged = {k: v for k, v in OK4X.items() if k != "fam"}
    assert "불일치" in L.open_live(FakeDB(), "XUSDT", EV, untagged, svc_factory=_svc(created), active_fn=lambda db: [],
                                 price_now=100, fam=F)[1] and created == []
    callers = sorted(str(p).replace("\\", "/") for p in pathlib.Path("app").rglob("*.py")
                     if "open_live(" in p.read_text(encoding="utf-8").replace("def open_live(", ""))
    assert callers == ["app/workers/pump_flip_i4_live_worker.py", "app/workers/pump_flip_tf_worker.py", "app/workers/pump_flip_wait_worker.py"]      # Fix 573 가격 대기 — 같은 잠금
