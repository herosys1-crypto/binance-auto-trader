"""Fix 548 — 설정·그림자·관제실 배선: 1번·3번 실주문 = 2배·확장·사다리 · 1배 갈래는 그림자만."""
from decimal import Decimal

import pytest

from app.services import pump_flip_confirm as C
from app.services import pump_flip_extend as X
from app.services import pump_flip_live as L
from app.workers import pump_flip_confirm_worker as CW
from app.workers import pump_flip_i4_live_worker as LW
from tests.test_fix543_pump_confirm import H1, T0, bar, env  # noqa: F401
from tests.test_fix501_pump_flip_live import FakeDB, _START_OK, _svc, created_si


def test_arms_and_live_rows_match():
    p = C.Params()
    assert {a: (C.IND_ARMS[a], C.ARMS[a], p.exits(a), p.ext(a)) for a in sorted(C.EXT_ARMS)} == {
        "g2": (2, None, (0.125, 0.30), (58.0, 0.5, 60.0)), "g3": (1, None, (0.25, 0.60), (58.0, 0.5, 60.0)),
        "h2": (2, 0.03, (0.125, 0.30), (58.0, 0.5, 60.0)), "h3": (1, 0.03, (0.25, 0.60), (58.0, 0.5, 60.0))}
    assert LW.ROW_MODES == {"pumpflip": "cfm4hg2", "pumpflipi4": "cfm4hh2", "pumpflipnow": "shadow"} and all(p.ext(a) is None for a in C.ARMS if a not in C.EXT_ARMS)
    assert C.Params.from_raw('{"x_sl":0.5,"x_at":0.6}').ext("g2") is None                      # 손절보다 먼 확장 = 확장 없음
    for m in list(C.ARMS):
        assert len("cfm4x" + m) <= 8 and (m == "00" or m in CW.ARM_NAMES)
    for f in (L.FAM_4H, L.FAM_I4):                                                             # 그림자와 실주문의 숫자가 같다
        e = L.extend_params(None, f)
        assert (e["roi"], e["part"], f.leverage) == (58.0, 0.5, 2)
        assert L.order_numbers({"side": "SHORT", "price": 100.0, "sl": 130.0, "tp": 87.5}, f)["sl_roi"] == 60.0


def test_extend_settings(monkeypatch):
    s = {}; monkeypatch.setattr(L, "_s", lambda db, k: s.get(k))
    for raw, want in (("0", 0.0), ("30", 0.3), ("100", 1.0), ("101", 0.5), ("-1", 0.5), ("x", 0.5), ("nan", 0.5), (None, 0.5)):
        s["pumpflip_extend_part_pct"] = raw
        assert L.extend_params(None, L.FAM_4H)["part"] == want and L.extend_params(None, L.FAM_I4)["part"] == 0.5
    s.update({"pumpflip_extend_roi": "65", "pumpflip_extend_max_roi": "60"})
    assert L.extend_params(None, L.FAM_I4) == {"part": 0.5, "roi": 65.0, "max_roi": 65.0}
    s.update({"pumpflip_extend_roi": "75", "pumpflip_extend_max_roi": "80"})                    # 한계 70 은 설정으로 못 넘는다
    assert L.extend_params(None, L.FAM_I4) == {"part": 0.5, "roi": 58.0, "max_roi": 70.0} and C.EXT_MAX_ROI == L.EXT_MAX_ROI
    assert X.meta_for({"part": 0.0, "roi": 58, "max_roi": 70}) is None and X.meta_for(None) is None
    assert set(L.SETTINGS) >= {"pumpflip_extend_part_pct", "pumpflipi4_extend_part_pct", "pumpflip_extend_roi", "pumpflip_extend_max_roi"} and "pumpflipi4_stop_enabled" not in L.SETTINGS


@pytest.mark.parametrize("fam,ev_sl", [(L.FAM_4H, 130.0), (L.FAM_I4, 130.0), (L.FAM_4HX, 120.0)])
@pytest.mark.parametrize("part", [0.5, 0.0])
def test_plan_is_written_on_the_instance(monkeypatch, fam, ev_sl, part):
    monkeypatch.setattr(L, "_mainnet_account_id", lambda db: 3); monkeypatch.setattr(L, "_s", lambda db, k: None)
    p = {"ok": True, "why": "", "margin": 1000.0, "loss_limit": 1500.0, "max_concurrent": 3, "fam": fam.key, "sides": "SHORT"}
    if fam.s_extend:
        p["extend"] = {"part": part, "roi": 58.0, "max_roi": 70.0}
    assert L.open_live(FakeDB(), "XUSDT", {"side": "SHORT", "price": 100.0, "sl": ev_sl, "tp": 87.5, "t": 1, "sig_t": 0}, p, svc_factory=_svc([]),
                       active_fn=lambda db: [], price_now=100.0, exec_factory=_START_OK, fam=fam)[0]
    si = created_si[-1]
    assert si.entry_signal_meta.get("ext") == ({"part": 0.5, "roi": 58.0, "max_roi": 70.0, "state": "wait", "tries": 0} if part and fam.s_extend else None)
    assert si.entry_signal_meta["sig_t"] == 0 and si.tp1_pct_override == Decimal("25.0")


def test_shadow_row_extends_and_stops(env):   # noqa: F811
    """그림자 행 전체 흐름: 진입 → 129 확장 → 새 평단의 +30% 에서 손절 · 이유에 「·확장」 · 1배는 아직 열려 있다."""
    env["base"]()
    up = [bar(0, 100, 100, 95, 96), bar(1, 96, 97, 95, 96), bar(2, 96, 125, 96, 124), bar(3, 124, 136, 120, 134), bar(4, 134, 136, 130, 133)]
    env["k"]["XUSDT"] = [bar(i, 100, 101, 99, 100) for i in range(-400, 0)] + up
    from app.models.pump_flip_trade import PumpFlipTrade as Row
    with CW.SessionLocal() as db:                                                             # 진입 판정은 다른 시험이 본다 — 여기서는 열린 행을 둔다
        for a in ("g2", "g3", "h2", "h3"):
            tp, sl = C.Params().exits(a)
            db.add(Row(mode="cfm4h" + a, symbol="XUSDT", side="SHORT", signal_ts=T0 - 4 * H1, entry_ts=T0 + H1, entry_price=Decimal("96"), sl_price=Decimal(str(96 * (1 + sl))),
                       tp_price=Decimal(str(96 * (1 - tp))), status="OPEN", opened_at=db.query(Row).first().opened_at))
        db.commit()
    env["now"] = T0 + 5 * H1 + 1
    CW.run_pump_flip_confirm_once(); r = env["rows"]()
    avg = 1.5 / (1 / 96 + 0.5 / (96 * 1.29))
    for a in ("g2", "h2"):
        k = r["cfm4h" + a, "XUSDT"]
        assert (k.status, k.exit_reason) == ("CLOSED", "손절·확장") and float(k.exit_price) == pytest.approx(avg * 1.3, rel=1e-6) and -92 < float(k.roi_pct) < -90
        assert r["cfm4h" + a[0] + "3", "XUSDT"].status == "OPEN"
    assert sum("확장" in x for _, b in env["tg"] for x in b.split("\n")) == 2


def test_screen_labels():
    from app.api.v1 import strategy_activity as SA
    src = open(SA.__file__, encoding="utf-8").read()
    for f in ("cfm4h", "cfm4x"):
        for a in C.EXT_ARMS:
            assert src.count(f'"{f}{a}"') == 2
    from app.services import auto_control as AC
    p = {x.fam: x for x in AC.panels()}
    assert "pumpflipi4_extend_part_pct" in {c.key for c in p["pumpflipi4"].ctls} and "한 번만 산다" in p["pumpflip"].note
