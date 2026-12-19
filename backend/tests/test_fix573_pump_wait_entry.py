"""Fix 573 — 급등 정점 실주문: 숏 신호 뒤 실제 가격 +7% · 롱 신호 뒤 −7% 에서 진입 (한 신호 한 번 · 72시간 · 끄면 옛 즉시 진입)."""
from decimal import Decimal

import pytest

from app.services import pump_flip_live as L, pump_flip_wait as PW
from app.workers import pump_flip_i4_live_worker as LW, pump_flip_wait_worker as WW, pump_flip_worker as W
from tests.test_fix501_pump_flip_live import FakeDB, _START_OK, _svc, created_si
from tests.test_fix544_pump_i4_live import H4_READY, READY, T, env, settings  # noqa: F401

SIG = T - 3 * W.H4
MIN = 60_000


@pytest.fixture
def w(env, settings, monkeypatch):  # noqa: F811
    settings.update(H4_READY); settings["pumpflip_wait_pct"] = "7"
    env["px"], env["asked"], env["dup"] = {}, [], False

    def price(bc, s):
        env["asked"].append(s)
        return env["px"].get(s, 100.0)
    monkeypatch.setattr(W, "_last_price", price)
    monkeypatch.setattr(WW, "SessionLocal", LW.SessionLocal)
    monkeypatch.setattr(WW, "already_bought", lambda db, s, t: env["dup"])
    env["changed"] = 0
    monkeypatch.setattr(WW, "_changed_ms", lambda db: env["changed"])
    d = env["r"].delete
    env["r"].delete = lambda *ks: [d(k) for k in ks]
    env["r"].set(WW.SINCE_KEY, "0")                                           # 오래 전에 켜 둔 상태
    return env


def go(w, px=None, dt=0):
    w["now"] += dt
    if px is not None:
        w["px"]["A"] = px
    return WW.run_pump_flip_wait_once()


def test_short_waits_for_plus_7_real_price(w):
    w["row"]("A", mode="shadow")
    for px in (100, 93, 104, 106.99, None):                                  # 3.5%(=2배 ROI 7%)·내려감·못 미침 → 안 산다
        go(w, px, MIN)
    assert w["opened"] == [] and w["tg"] == []
    s = go(w, 107.2, MIN)
    sym, ev, ok, fam = w["opened"][0]
    assert s["opened"] == 1 and (sym, ev["side"], fam) == ("A", "SHORT", "pumpflip") and ev["price"] == 107.2
    assert ev["sl"] == pytest.approx(107.2 * 1.25) and ev["sig_t"] == SIG and ev["t"] == w["now"] and ev["wait"] == {"pct": 7.0, "base": 100.0}
    assert "진입 #1" in w["tg"][0] and "더 오른" in w["tg"][0]
    for px in (107.5, 120, 108):
        go(w, px, MIN)
    assert len(w["opened"]) == 1 and len(w["tg"]) == 1                          # 한 신호 한 번


def test_long_waits_for_minus_7(w):
    w["row"]("A", mode="shadow", side="LONG")
    for px in (100, 107.2, 130, 93.1):
        go(w, px, MIN)
    assert w["opened"] == []                                                   # 오르면 사지 않는다 (사장님 정정: 롱 = −7%)
    go(w, 92.9, MIN)
    ev = w["opened"][0][1]
    assert ev["side"] == "LONG" and ev["sl"] == pytest.approx(92.9 * 0.85) and "더 내린" in w["tg"][0]


def test_long_switch_and_family_off(w, settings):  # noqa: F811
    settings["pumpflip_long_enabled"] = "0"
    w["row"]("A", mode="shadow", side="LONG")
    go(w, 92.9); assert w["opened"] == []
    settings["pumpflip_long_enabled"] = "1"; settings["pumpflip_mode"] = "shadow"
    assert go(w, 92.9)["waiting"] == [] and w["opened"] == []


def test_two_arms_one_order_first_touch(w):
    """지표 확인 신호가 더 낮은 가격에서 났으면 그쪽 +7% 가 먼저 닿는다 — 바로 갈래는 다시 사지 않는다. 손절은 그 갈래 폭(30%)."""
    from sqlalchemy import update
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    w["row"]("A", mode="shadow"); w["row"]("A", mode="cfm4hg2", t=T + 1)
    with WW.SessionLocal() as db:
        db.execute(update(Row).where(Row.mode == "cfm4hg2").values(entry_price=Decimal("90"), sl_price=Decimal("117"))); db.commit()
    go(w, 96.5, MIN)
    assert len(w["opened"]) == 1 and w["opened"][0][1]["sl"] == pytest.approx(96.5 * 1.3) and w["opened"][0][1]["wait"]["base"] == 90.0
    go(w, 107.5, MIN); assert len(w["opened"]) == 1


def test_closed_shadow_still_waits_but_old_and_expired_do_not(w):
    w["row"]("A", mode="shadow", status="CLOSED")                              # 그림자 손절이 먼저 닿아도 기다린다
    go(w, 107.1, 71 * PW.H1_MS); assert len(w["opened"]) == 1
    w["row"]("B", mode="shadow"); w["px"]["B"] = 107.1
    go(w, dt=2 * PW.H1_MS); assert len(w["opened"]) == 1                        # 72시간 지남


def test_signals_before_switch_on_are_ignored(w):
    w["r"].delete(WW.SINCE_KEY)
    w["row"]("A", mode="shadow")                                               # 기능을 켜기 전 신호
    go(w, 107.1); go(w, 107.1, MIN); assert w["opened"] == [] and w["asked"] == []


def test_overshoot_waits_then_buys(w):
    w["row"]("A", mode="shadow")
    assert go(w, 111.0)["waiting"][0]["sym"] == "A" and w["opened"] == []
    go(w, 109.0, MIN); assert len(w["opened"]) == 1


def test_transient_failures_retry_and_unknown_does_not(w, monkeypatch):
    w["row"]("A", mode="shadow")
    monkeypatch.setattr(L, "with_open_lock", lambda r, fn: (False, "잠금"))
    assert go(w, 107.1)["waiting"] and w["tg"] == []
    monkeypatch.setattr(L, "with_open_lock", lambda r, fn: fn())
    real = L.open_live
    monkeypatch.setattr(L, "open_live", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("secret")))
    s = go(w, 107.1, MIN)
    assert s["refused"] == 1 and "사람 확인" in w["tg"][0] and "secret" not in w["tg"][0]
    monkeypatch.setattr(L, "open_live", real)
    go(w, 107.1, MIN); assert w["opened"] == []                                # 나갔을 수도 있다 → 다시 사지 않는다


def test_refused_once_and_db_duplicate(w, monkeypatch):
    w["row"]("A", mode="shadow"); n = []
    monkeypatch.setattr(L, "open_live", lambda *a, **k: n.append(1) or (False, "동시 상한 3/3"))
    go(w, 107.1); go(w, 107.1, MIN)
    assert len(n) == 1 and len(w["tg"]) == 1
    w["dup"] = True; w["row"]("B", mode="shadow"); w["px"]["B"] = 107.1
    go(w, dt=MIN); assert len(n) == 1                                          # Redis 표식이 없어도 DB 기록으로 막는다


def test_random_storm_never_orders_twice(w, monkeypatch):
    """가격·시각·잠금 실패·주문 예외·Redis 비워짐을 무작위로 섞어도 한 신호의 주문은 한 번 이하이고, 늘 +7%~+10.21% 안에서다."""
    import random
    w["row"]("A", mode="shadow"); w["row"]("A", mode="cfm4hg2", t=T + 1)
    start, lock, hit = w["now"], {"ok": True}, 0
    monkeypatch.setattr(L, "with_open_lock", lambda r, fn: fn() if lock["ok"] else (False, "잠금"))
    for seed in range(60):
        rnd, orders, boom = random.Random(seed), [], [False]
        for k in [k for k in w["r"].d if k.startswith("pumpflipi4:")]:
            w["r"].delete(k)
        w["now"] = start
        monkeypatch.setattr(WW, "already_bought", lambda db, s, t: bool(orders))

        def op(db, sym, ev, p, price_now=None, fam=None):
            orders.append(ev["price"])                                        # 주문은 나갔다 — 그 뒤에 예외가 날 수도 있다
            if boom[0]:
                raise RuntimeError()
            return True, "#1"
        monkeypatch.setattr(L, "open_live", op)
        for _ in range(25):
            lock["ok"], boom[0] = rnd.random() > 0.3, rnd.random() < 0.3
            if rnd.random() < 0.15:
                for k in [k for k in w["r"].d if k.startswith("pumpflipi4:")]:
                    w["r"].delete(k)
            go(w, rnd.uniform(96, 114), rnd.randint(1, 200) * MIN)
        assert len(orders) <= 1 and all(107 <= p <= 110.2101 for p in orders)
        hit += len(orders)
    assert hit > 30                                                           # 헛도는 시험이 아니다


def test_redis_mark_failure_means_no_order(w, monkeypatch):
    w["row"]("A", mode="shadow"); real = w["r"].set

    def bad(k, *a, **kw):
        if k.startswith("pumpflipi4:"):
            raise ConnectionError()
        return real(k, *a, **kw)
    monkeypatch.setattr(w["r"], "set", bad)
    go(w, 107.1); assert w["opened"] == []


def test_ban_means_no_price_calls(w):
    w["row"]("A", mode="shadow"); w["ban"] = 30
    assert go(w, 107.1)["skipped"] == "ip_ban" and w["asked"] == []


@pytest.mark.parametrize("after", [1, 2])
def test_ban_in_the_middle_stops_everything(w, monkeypatch, after):
    """after 번째 시세 조회 직후 차단 — 이미 읽은 값으로 다른 갈래가 조회·주문하지 않는다."""
    from sqlalchemy import update
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    w["row"]("A", mode="shadow"); w["row"]("B", mode="shadow"); w["row"]("A", mode="cfm4hg2", t=T + 1)
    with WW.SessionLocal() as db:
        db.execute(update(Row).where(Row.mode == "cfm4hg2").values(entry_price=Decimal("90"), sl_price=Decimal("117"))); db.commit()

    def price(bc, s):
        w["asked"].append(s)
        if len(w["asked"]) >= after:
            w["ban"] = 60
        return 96.5
    monkeypatch.setattr(W, "_last_price", price)
    assert go(w)["skipped"] == "ip_ban" and len(w["asked"]) == after and w["opened"] == []
    w["ban"] = 0; monkeypatch.setattr(W, "_last_price", lambda bc, s: 96.5)
    go(w, dt=MIN); assert len(w["opened"]) == 1                                # 풀리면 이어서 산다


def test_ban_between_check_and_lock(w, monkeypatch):
    w["row"]("A", mode="shadow")

    def lock(r, fn):
        w["ban"] = 60
        return fn()
    monkeypatch.setattr(L, "with_open_lock", lock)
    go(w, 107.1); assert w["opened"] == [] and len(w["asked"]) == 1


def test_setting_toggled_off_and_on_forgets_old_signals(w):
    w["row"]("A", mode="shadow"); w["changed"] = w["now"]                      # 7→0→7 을 워커가 못 봤어도 바꾼 시각은 DB 에 남는다
    go(w, 107.1, MIN); assert w["opened"] == []


def test_immediate_worker_stands_down_and_comes_back(w, settings):  # noqa: F811
    settings.update(READY)
    for m in ("shadow", "cfm4hg2", "cfm4hh2"):
        w["row"]("A", mode=m)
    z = LW.run_pump_flip_i4_live_once()
    assert w["opened"] == [] and all(v["rows"] == 0 and v["ready"] and v["wait"] == 7 for v in z.values())
    assert "7% 더 간 다음 진입" in LW.board_line(w["r"].get("pumpflip:now_last"))
    settings.pop("pumpflip_wait_pct"); assert L.wait_params(None)["pct"] == 0   # (fixture 의 옛 방식)
    LW.run_pump_flip_i4_live_once(); assert len(w["opened"]) == 1
    go(w, 107.1, MIN); assert len(w["opened"]) == 1 and w["r"].get(WW.SINCE_KEY) is None


def test_defaults_are_the_owners_numbers(monkeypatch):
    monkeypatch.setattr(L, "_s", lambda db, k: None)
    assert L.wait_params(None) == {"pct": 7.0, "hours": 72.0}
    monkeypatch.setattr(L, "_s", lambda db, k: (_ for _ in ()).throw(RuntimeError()))
    assert L.wait_params(None)["pct"] == 7.0                                   # 조회 실패가 즉시 진입으로 새지 않는다


def test_real_open_live_numbers_both_sides(monkeypatch, settings):  # noqa: F811
    from datetime import datetime, timezone
    settings.update(H4_READY); monkeypatch.setattr(L, "_mainnet_account_id", lambda db: 3)
    now = datetime(2026, 12, 21, tzinfo=timezone.utc)
    for fam, side, px, row_sl, sl, roi in ((L.FAM_4HN, "SHORT", 107.0, 102.0, 25.0, 50), (L.FAM_4HL, "LONG", 93.0, 85.0, 15.0, 30), (L.FAM_4H, "SHORT", 107.0, 130.0, None, 60)):
        ev = PW.event(side, px, now=1, sig_t=0, base=100.0, pct=7, row_sl=row_sl, sl_pct=sl); made = []
        ok, why = L.open_live(FakeDB(), "XUSDT", ev, L.live_params(None, fam), svc_factory=_svc(made), active_fn=lambda db: [], now=now,
                              price_now=px, exec_factory=_START_OK, fam=fam)
        si = created_si[-1]
        assert ok, why
        assert made[0]["side"] == side and made[0]["leverage_override"] == 2 and float(si.force_sl_roi_override) == pytest.approx(roi)
        assert si.entry_signal_meta["wait"] == {"pct": 7, "base": 100.0} and ("ext" in si.entry_signal_meta) == (fam is L.FAM_4H)


def test_already_bought_reads_db():
    from types import SimpleNamespace as NS
    db = lambda rows: NS(execute=lambda q: NS(all=lambda: rows))              # noqa: E731
    f = WW.already_bought
    assert f(db([({"sig_t": 5}, "STAGE1_OPEN", 1)]), "A", 5) and f(db([({"sig_t": 5}, "COMPLETED", 1)]), "A", 5) and f(db([({"sig_t": 5}, "WAITING", 0)]), "A", 5)
    assert not f(db([({"sig_t": 5}, "STOPPED", 0), ({"sig_t": 4}, "STAGE1_OPEN", 1), (None, "STAGE1_OPEN", 1)]), "A", 5)


def test_wiring():
    from app.services import auto_control as AC
    src = open("app/workers/scheduler_runner.py", encoding="utf-8").read()
    assert 'guarded_job("pump_flip_wait", 50' in src
    p = [x for x in AC.panels() if x.fam == "pumpflip"][0]
    assert {L.S_WAIT, L.S_WAIT_H, L.S_LONG, L.S_WAIT_SL_SHORT, L.S_WAIT_SL_LONG} <= {c.key for c in p.ctls}
    assert WW.board_line('{"pct":7,"waiting":[{"sym":"AUSDT","side":"SHORT","trigger":1.07}]}') == "⏳ 7% 대기 1 (A SHORT 1.07)" and WW.board_line(None) is None
