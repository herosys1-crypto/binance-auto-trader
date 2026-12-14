"""Fix 547 — 1번(급등 정점 4H) 새 방식: 지표 8개가 처음 모두 약세가 된 봉에서 SHORT · 1배 · 익절 10% 전량 · 손절 60%."""
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.services import pump_flip_confirm as C
from app.services import pump_flip_live as L
from app.workers import pump_flip_i4_live_worker as LW
from tests.test_fix501_pump_flip_live import FakeDB, _START_OK, _svc, created_si
from tests.test_fix544_pump_i4_live import H4_READY, READY, env, settings  # noqa: F401 — 같은 가짜 환경

F, H1, T0 = L.FAM_4H, C.H1, 1_790_006_400_000 // (4 * C.H1) * 4 * C.H1
NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)
EV = {"type": "open", "side": "SHORT", "price": 100.0, "sl": 160.0, "tp": 90.0, "t": 1, "sig_t": 0}


def rows(n, px=lambda i: 100.0, start=0):
    return [{"t": T0 + i * H1, "o": px(i), "h": px(i) + 1, "l": px(i) - 1, "c": px(i), "v": 1.0, "done": True} for i in range(start, n)]


def find(gate, n=130, **kw):
    return C.find_entry(100.0, T0, rows(n, **kw), C.ARMS["g1"], 120, gate)


def test_entry_is_first_all_bearish_bar_whatever_the_price():
    assert C.ARMS["g1"] is None and C.IND_ARMS["g1"] == 1 and C.Params().exits("g1") == (0.10, 0.60)
    assert find({T0 + 5 * H1: True, T0 + 9 * H1: True}) == (T0 + 6 * H1, 100.0)
    assert find({T0 + 5 * H1: True}, px=lambda i: 100.0 + i) == (T0 + 6 * H1, 106.0)                     # 신호가보다 올라 있어도 들어간다
    assert find({T0 - H1: True}) == (T0, 100.0)                                                         # 신호 봉 마감 순간 이미 모두 약세
    assert find({T0 - 2 * H1: True}) == "expired" == find({})                                          # 신호 전 봉은 안 본다
    assert find({T0 + 119 * H1: True}) == (T0 + 120 * H1, 100.0) and find({T0 + 120 * H1: True}) == "expired"
    assert find(None) == "expired" and find({}, n=50) is None                                          # 지표 없이는 안 들어간다
    # 다른 갈래는 신호 순간을 보지 않는다(Fix 543 그대로)
    assert C.find_entry(100.0, T0, rows(130), 0.03, 120, {T0 - H1: True}) == "expired"


def test_params_range():
    assert C.Params.from_raw('{"g_tp":0.12,"g_sl":0.5}').exits("g1") == (0.12, 0.5)
    for bad in ('{"g_tp":0.9,"g_sl":2}', '{"g_tp":"x","g_sl":null}', "x", ""):
        assert C.Params.from_raw(bad).exits("g1") == (0.10, 0.60)


def test_order_is_1x_full_tp_short_only(monkeypatch, settings):  # noqa: F811
    settings.update(H4_READY); settings.update({"pumpflip_tp1_roi": "35", "pumpflip_trailing_retrace_pct": "15"})      # 사다리 칸은 1번에 안 먹는다
    monkeypatch.setattr(L, "_mainnet_account_id", lambda db: 3)
    p, made = L.live_params(None, F), []
    assert p["ok"] and p["sides"] == "SHORT" and "stop" not in p
    go = lambda ev, px=100.5: L.open_live(FakeDB(), "XUSDT", ev, p, svc_factory=_svc(made), active_fn=lambda db: [], now=NOW,      # noqa: E731
                                          price_now=px, exec_factory=_START_OK, fam=F)
    assert "실주문 방향" in go(dict(EV, side="LONG", sl=85.0, tp=125.0))[1] and made == []
    assert go(EV)[0]
    si = created_si[-1]
    assert (si.tp1_pct_override, si.force_sl_roi_override, si.force_sl_enabled_override) == (Decimal("10.0"), Decimal("60.0"), True)
    assert made[0]["leverage_override"] == 1 and made[0]["entry_origin"] == "auto_pumpflip" and si.entry_signal == "pumpflip"
    kw = L.template_kwargs("XUSDT", "SHORT", 1000, NOW, F)
    assert (kw["strategy_type"], kw["leverage"], kw["tp1_qty_ratio"], kw["total_capital"]) == ("pump_flipg1", 1, 100, 1000)


def test_needs_confirm_shadow(settings):  # noqa: F811
    """그림자 행이 주문 신호다 — 그림자를 끄면 「준비됨」이라고 말하지 않는다."""
    settings.update(H4_READY); settings.update(READY)
    for v in ("off", "0", "FALSE"):
        settings["pumpflip_confirm_mode"] = v
        assert not L.live_params(None, F)["ok"] and "확인 진입 그림자" in L.live_params(None, F)["why"] and not L.live_params(None, L.FAM_I4)["ok"]
    for v in ("shadow", "on", None, ""):
        settings["pumpflip_confirm_mode"] = v
        assert L.live_params(None, F)["ok"]
    assert L.live_params(None, L.FAM_4HX)["ok"] is False


def test_wiring():
    from app.services import auto_control as AC, auto_family_registry as R, risk_service as RS, tp_sl_orchestrator as T
    assert R.family_for(strategy_type="pump_flipg1", template_name="PUMPFLIP_X", entry_origin="auto_pumpflip").key == "pumpflip"
    assert {L.FAM_4H.stype, L.FAM_I4.stype} == set(T.FULL_TP_STYPES) and {L.FAM_4H.signal, L.FAM_I4.signal} == set(RS.LIQ_GUARD_SIGNALS)
    p = {x.fam: x for x in AC.panels()}
    assert "1배" in p["pumpflip"].label and not {"pumpflip_tp1_roi", "pumpflip_trailing_retrace_pct"} & {c.key for c in p["pumpflip"].ctls}
    assert {"pumpflip_tp1_roi", "pumpflip_trailing_retrace_pct"} <= {c.key for c in p["pumpflip4hx"].ctls}


# ---------- 주문 워커 ----------
def test_worker_orders_g1_once_and_i4_yields(env, settings):  # noqa: F811
    env["row"]("A", mode="cfm4hg1"); env["row"]("A", mode="cfm4hs6"); env["row"]("B", mode="cfm4hs6"); env["row"]("C", mode="cfm4xg1")
    z = LW.run_pump_flip_i4_live_once()
    assert env["opened"] == [] and not z["pumpflip"]["ready"] and not z["pumpflipi4"]["ready"]              # 기본 = 주문 없음
    settings.update(H4_READY); settings.update(READY)
    z = LW.run_pump_flip_i4_live_once()
    assert [(o[0], o[3]) for o in env["opened"]] == [("A", "pumpflip")] and z["pumpflip"]["opened"] == 1 and "둘 중 하나만" in z["pumpflipi4"]["why"]
    env["now"] += 11 * 60_000
    assert LW.run_pump_flip_i4_live_once()["pumpflip"]["rows"] == 0 and len(env["opened"]) == 1
    assert LW.board_line(env["r"].get("pumpflip:order_last")).startswith("실주문 준비됨 · ") and env["r"].get("pumpflip:last") is None
    settings["pumpflip_mode"] = "shadow"                                                                    # 1번 끔 → 지표 합의가 주문하되, 1번이 이미 산 신호(A)는 다시 안 산다
    LW.run_pump_flip_i4_live_once()
    assert [(o[0], o[3]) for o in env["opened"][1:]] == [("B", "pumpflipi4")]


def test_one_family_failure_does_not_block_the_other(env, settings, monkeypatch):  # noqa: F811
    settings.update(READY); env["row"]("B")
    real = LW.run_family
    monkeypatch.setattr(LW, "run_family", lambda fam: (_ for _ in ()).throw(RuntimeError("x")) if fam is F else real(fam))
    z = LW.run_pump_flip_i4_live_once()
    assert z["pumpflip"] == {"error": "RuntimeError"} and z["pumpflipi4"]["opened"] == 1


def test_fresh_window(env, settings):  # noqa: F811
    from tests.test_fix544_pump_i4_live import T
    settings.update(H4_READY)
    env["row"]("OLD", mode="cfm4hg1", t=T - H1); env["row"]("FUT", mode="cfm4hg1", t=T + H1); env["row"]("END", mode="cfm4hg1", status="CLOSED")
    assert LW.run_family(F)["rows"] == 0


@pytest.mark.parametrize("fam", list(L.LIVE_FAMS.values()))
def test_every_family_position_is_inside_its_margin(fam):
    assert fam.sl_roi_max <= (92 if fam.leverage == 1 else 100) and fam.leverage in (1, 2) and (fam.leverage == 1) == fam.full_tp == fam.needs_rows
