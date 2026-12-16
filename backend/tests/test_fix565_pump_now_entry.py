"""Fix 565 — 급등 정점 1번 「바로 진입」 갈래 되살리기 + 지금 방식(지표 확인 뒤)과 함께 · 같은 신호는 먼저 조건이 맞은 쪽만."""
from datetime import datetime, timezone
from decimal import Decimal

from app.services import pump_flip_live as L
from app.workers import pump_flip_i4_live_worker as LW
from tests.test_fix501_pump_flip_live import FakeDB, _START_OK, _svc, created_si
from tests.test_fix544_pump_i4_live import H4_READY, READY, env, settings  # noqa: F401 — 같은 가짜 환경

N, F = L.FAM_4HN, L.FAM_4H
NOW = datetime(2026, 12, 16, tzinfo=timezone.utc)
EV = {"type": "open", "side": "SHORT", "price": 100.0, "sl": 120.0, "tp": 87.5, "t": 1, "sig_t": 0}


def test_family_is_1번_with_old_entry_shape(settings):  # noqa: F811
    """설정·표식·출처는 1번 그대로, 유형만 옛 바로 진입(pump_flip) · 2배 · 25% 사다리 · 확장 없음 · SHORT 만."""
    assert (N.key, N.signal, N.origin, N.s_mode, N.s_margin, N.s_loss, N.s_maxc) == (F.key, F.signal, F.origin, F.s_mode, F.s_margin, F.s_loss, F.s_maxc)
    assert (N.stype, N.leverage, N.full_tp, N.s_extend, N.needs_rows, N.sides_default) == ("pump_flip", 2, False, None, False, "SHORT")
    assert L.LIVE_FAMS["pumpflip"] is F and L.fam_by_origin("auto_pumpflip") is F          # 확장·전면 중단 예외는 1번 설정으로 판단(같은 칸)
    settings.update(H4_READY)
    p = L.live_params(None, N)
    assert p["ok"] and "extend" not in p and p["sides"] == "SHORT" and p["fam"] == "pumpflip"
    settings["pumpflip_now_enabled"] = "0"
    assert not L.live_params(None, N)["ok"] and "갈래만 끔" in L.live_params(None, N)["why"] and L.live_params(None, F)["ok"]   # 지금 방식은 그대로
    settings["pumpflip_now_enabled"] = "1"; settings["pumpflip_mode"] = "shadow"
    assert not L.live_params(None, N)["ok"] and not L.live_params(None, F)["ok"]           # 1번 모드를 끄면 둘 다 꺼짐
    assert L.SETTINGS["pumpflip_now_enabled"][0] == "1"


def test_order_numbers_match_old_live(monkeypatch, settings):  # noqa: F811
    settings.update(H4_READY)
    monkeypatch.setattr(L, "_mainnet_account_id", lambda db: 3)
    made = []
    ok, why = L.open_live(FakeDB(), "XUSDT", EV, L.live_params(None, N), svc_factory=_svc(made), active_fn=lambda db: [], now=NOW,
                          price_now=100.5, exec_factory=_START_OK, fam=N)
    assert ok, why
    si = created_si[-1]
    assert made[0]["leverage_override"] == 2 and made[0]["entry_origin"] == "auto_pumpflip" and si.entry_signal == "pumpflip"
    assert si.force_sl_roi_override == Decimal("40.0") and si.tp1_pct_override == Decimal("25.0")      # 손절 가격 20% × 2 · TP1 25(사다리)
    assert "ext" not in si.entry_signal_meta and si.entry_signal_meta["fix"] == "Fix565"                # 확장 없음
    kw = L.template_kwargs("XUSDT", "SHORT", 1000, NOW, N)
    assert (kw["strategy_type"], kw["leverage"], kw["tp1_qty_ratio"], kw["tp4_qty_ratio"]) == ("pump_flip", 2, 25, 25)
    long_ev = dict(EV, side="LONG", sl=85.0, tp=125.0)
    assert "실주문 방향" in L.open_live(FakeDB(), "YUSDT", long_ev, L.live_params(None, N), svc_factory=_svc(made), active_fn=lambda db: [],
                                       now=NOW, price_now=100.0, exec_factory=_START_OK, fam=N)[1]


def test_now_first_then_confirm_skips_same_signal(env, settings):  # noqa: F811
    """1차 그림자 행(바로 진입) → 같은 신호의 지표 확인 행(cfm4hg2)이 나중에 와도 다시 사지 않는다."""
    settings.update(H4_READY)
    env["row"]("A", mode="shadow")
    z = LW.run_pump_flip_i4_live_once()
    assert [(o[0], o[3]) for o in env["opened"]] == [("A", "pumpflip")] and z["pumpflipnow"]["opened"] == 1
    env["now"] += 11 * 60_000
    env["row"]("A", mode="cfm4hg2")                                       # 같은 신호 시각(signal_ts) — 확인 진입이 뒤에 옴
    z = LW.run_pump_flip_i4_live_once()
    assert len(env["opened"]) == 1 and z["pumpflip"]["rows"] == 0
    assert env["r"].get("pumpflip:now_last") and LW.board_line(env["r"].get("pumpflip:now_last")).startswith("실주문 준비됨")
    assert "바로 진입" in LW.TITLES["pumpflipnow"]


def test_now_refused_then_confirm_can_buy(env, settings, monkeypatch):  # noqa: F811
    """바로 진입이 주문 없이 거절(가격 이탈 등) → 지표 확인 갈래가 같은 신호를 살 수 있다(먼저 조건이 맞은 쪽)."""
    settings.update(H4_READY)
    real = L.open_live
    calls = []

    def op(db, sym, ev, p, price_now=None, fam=None):
        calls.append(fam.stype)
        if fam is N:
            return False, "가격이 판정 종가에서 4.0% 움직임 — 쫓지 않음"
        return real(db, sym, ev, p, price_now=price_now, fam=fam)
    monkeypatch.setattr(L, "open_live", op)
    env["row"]("A", mode="shadow"); env["row"]("A", mode="cfm4hg2")
    LW.run_pump_flip_i4_live_once()
    assert calls == ["pump_flip", "pump_flipg2"] and [(o[0], o[3]) for o in env["opened"]] == [("A", "pumpflip")]
    for _ in range(2):
        env["now"] += 11 * 60_000
        LW.run_pump_flip_i4_live_once()
    assert len(env["opened"]) == 1 and calls == ["pump_flip", "pump_flipg2"]                 # 각 갈래는 한 신호를 한 번만 시도


def test_now_switch_off_keeps_confirm(env, settings):  # noqa: F811
    settings.update(H4_READY); settings["pumpflip_now_enabled"] = "0"
    env["row"]("A", mode="shadow"); env["row"]("A", mode="cfm4hg2")
    z = LW.run_pump_flip_i4_live_once()
    assert not z["pumpflipnow"]["ready"] and [(o[0], o[3]) for o in env["opened"]] == [("A", "pumpflip")] and z["pumpflip"]["opened"] == 1


def test_now_ignores_long_old_and_other_modes(env, settings):  # noqa: F811
    settings.update(H4_READY); settings["pumpflip_now_enabled"] = "1"
    env["row"]("L", mode="shadow", side="LONG"); env["row"]("O", mode="shadow", t=env["now"] - 31 * 60_000 - 120_000)
    env["row"]("C", mode="shadow", status="CLOSED"); env["row"]("X", mode="shadow4x"); env["row"]("H", mode="shadow1h")
    z = LW.run_pump_flip_i4_live_once()
    assert z["pumpflipnow"]["rows"] == 0 and env["opened"] == []


def test_3번_still_yields_to_whoever_bought(env, settings):  # noqa: F811
    settings.update(H4_READY); settings.update(READY)
    env["row"]("A", mode="shadow"); env["row"]("A", mode="cfm4hh2")
    LW.run_pump_flip_i4_live_once()
    assert [(o[0], o[3]) for o in env["opened"]] == [("A", "pumpflip")]


def test_control_room_line():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "app/services/auto_control_state.py").read_text(encoding="utf-8")
    assert '"pumpflip:now_last"' in src and "바로 진입 " in src


def test_held_by_other_branch_is_retried_after_release(env, settings):  # noqa: F811
    """다른 갈래가 산 표식을 쥔 동안(겹친 실행) 지표 확인 갈래는 시도 표식을 남기지 않는다 → 풀리면 다음 회차에 산다 (Codex)."""
    settings.update(H4_READY); settings["pumpflip_now_enabled"] = "0"
    env["row"]("A", mode="cfm4hg2")
    from app.workers import pump_flip_worker as W
    sig = env["now"] - 120_000 - 3 * W.H4
    env["r"].set(f"pumpflipi4:done:A:{sig}", "pumpflipnow")                 # 바로 진입이 주문 처리 중
    assert LW.run_family(F)["rows"] == 0 and env["opened"] == []
    env["r"].delete(f"pumpflipi4:done:A:{sig}")                             # 바로 진입이 주문 없이 거절 → 표식 지움
    env["now"] += 11 * 60_000
    assert LW.run_family(F)["opened"] == 1 and [(o[0], o[3]) for o in env["opened"]] == [("A", "pumpflip")]


def test_redis_error_on_bought_mark_is_retried(env, settings, monkeypatch):  # noqa: F811
    """산 표식 쓰기 오류(주문 시작 전) → 시도 표식도 지움 → Redis 회복 뒤 다음 회차에 산다 (Codex 2회차)."""
    settings.update(H4_READY); settings["pumpflip_now_enabled"] = "0"
    env["row"]("A", mode="cfm4hg2")
    real, broken = env["r"].set, [True]

    def flaky(k, *a, **kw):
        if broken[0] and k.startswith("pumpflipi4:done:"):
            raise ConnectionError()
        return real(k, *a, **kw)
    monkeypatch.setattr(env["r"], "set", flaky)
    s = LW.run_family(F)
    from app.workers import pump_flip_worker as W
    sig = env["now"] - 120_000 - 3 * W.H4
    assert s["refused"] == 1 and env["opened"] == [] and env["r"].get(f"pumpflipi4:try:pumpflip:A:{sig}") is None
    broken[0] = False; env["now"] += 11 * 60_000
    assert LW.run_family(F)["opened"] == 1 and [o[0] for o in env["opened"]] == ["A"]
