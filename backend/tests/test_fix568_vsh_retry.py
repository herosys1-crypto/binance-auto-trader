"""Fix 568 VSH 재도전 SHORT(vshr) 그림자 — 순수 함수(app/services/vsh_retry.py) + 워커 연결(주문 없음).
연구 = scripts/entry_condition_study/retry_short_1_vsh_2026_12_18.py (FIX25 · 최대 3번)."""
from __future__ import annotations

from decimal import Decimal

import pytest

from app.services import vsh_retry as VR
from tests.test_fix561_vsh_shadow import H1, NOW, T0, _flat, _spike, env  # noqa: F401 — env = 공용 워커 고정물


def _b(t, o=1.0, h=1.01, l=0.99, c=1.0):
    return {"t": t, "o": o, "h": h, "l": l, "c": c, "v": 1.0}


# ── 순수 함수 ──
def test_constants_match_study():
    assert (VR.MODE, VR.TRIES, VR.WIN_BARS, VR.TP_R, VR.MIN_D, VR.MAX_D, VR.MAX_D_FIRST, VR.RETRY_BUF, VR.LOOK_LO, VR.LOOK_HI, VR.DAYS) == \
        ("vshr", 3, 240, 2.5, 0.015, 0.15, 0.30, 0.005, 3, 6, 10)
    assert len(VR.MODE) <= 8                                                  # mode = String(8)


def test_first_levels():
    sl, tp = VR.first_levels(1.0, 1.1)
    assert abs(sl - 1.1) < 1e-12 and abs(tp - 0.75) < 1e-12                  # d 10% → 익절 2.5R = −25%
    sl, tp = VR.first_levels(1.0, 1.005)
    assert abs(sl - 1.015) < 1e-12 and abs(tp - (1 - 2.5 * 0.015)) < 1e-12    # 최소 1.5%
    assert VR.first_levels(1.0, 1.31) is None                                 # 30% 초과 = 건너뜀
    assert VR.first_levels(1.2, 1.1) is None and VR.first_levels(0.0, 1.1) is None


def test_retry_trigger_and_levels():
    done = [_b(k * H1) for k in range(6)] + [_b(6 * H1, c=0.985, l=0.98)]
    assert abs(VR.retry_trigger(done) - 1.01 * 1.005) < 1e-12
    assert VR.retry_trigger(done[:-1] + [_b(6 * H1, c=0.99)]) is None         # 저가와 같음 = 아님(엄격히 아래)
    assert VR.retry_trigger(done[-6:]) is None                                # 봉 부족
    sl, tp = VR.retry_levels(1.0, 1.5)
    assert abs(sl - 1.15) < 1e-12 and abs(tp - 0.625) < 1e-12                 # 최대 15%
    sl, _ = VR.retry_levels(1.0, 0.9)
    assert abs(sl - 1.015) < 1e-12                                            # 손절 기준이 진입 아래여도 1.5%


def _r(sig, ent, status="CLOSED", roi=-20.0, exit_t=None):
    return {"signal_ts": sig, "entry_ts": ent, "status": status, "roi": roi if status == "CLOSED" else None,
            "exit_t": (ent + 5 * H1 if exit_t is None else exit_t) if status == "CLOSED" else None}


def test_plan_states():
    s0 = T0 - 50 * H1
    assert VR.plan([], NOW) == {"kind": "free"}
    assert VR.plan([_r(s0, s0 + H1, "OPEN")], NOW) == {"kind": "open"}
    st = VR.plan([_r(s0, s0 + H1)], NOW)
    assert st == {"kind": "retry", "signal_ts": s0, "after_t": s0 + 6 * H1, "deadline": s0 + 240 * H1, "n": 1}
    assert VR.plan([_r(s0, s0 + H1), _r(s0, s0 + 9 * H1, roi=5.0)], NOW)["kind"] == "free"            # 이기면 구간 끝
    assert VR.plan([_r(s0, s0 + H1), _r(s0, s0 + 9 * H1), _r(s0, s0 + 19 * H1)], NOW)["kind"] == "free"  # 3번 다 씀
    assert VR.plan([_r(s0, s0 + H1), _r(s0, s0 + 9 * H1)], NOW)["n"] == 2
    old = NOW - 241 * H1
    assert VR.plan([_r(old, old + H1)], NOW)["kind"] == "free"                                         # 240시간 지남
    # 새 구간이 있으면 그 구간만 본다
    assert VR.plan([_r(s0 - 300 * H1, s0 - 299 * H1, roi=9.0), _r(s0, s0 + H1)], NOW)["signal_ts"] == s0


def test_retry_due_window():
    st = {"kind": "retry", "signal_ts": 0, "after_t": 10 * H1, "deadline": 240 * H1, "n": 1}
    trig = lambda t: [_b(t - (6 - k) * H1) for k in range(6)] + [_b(t, c=0.98, l=0.97)]   # noqa: E731
    assert VR.retry_due(trig(11 * H1), st)
    assert not VR.retry_due(trig(10 * H1), st)                                # 손절 봉 자신은 아님
    assert not VR.retry_due(trig(240 * H1), st) and VR.retry_due(trig(239 * H1), st)
    assert not VR.retry_due(trig(11 * H1), {"kind": "free"})
    assert not VR.retry_due([_b(11 * H1 - (6 - k) * H1) for k in range(7)], st)   # 조건 아님


def test_replay_order():
    hrs = [_b(T0 + k * H1) for k in range(3)] + [_b(T0 + 3 * H1, l=0.74)]
    z = VR.replay(T0, 1.0, 1.1, 0.75, hrs)
    assert z["why"] == "익절" and abs(z["px"] - 0.75) < 1e-12
    both = hrs[:3] + [_b(T0 + 3 * H1, h=1.2, l=0.7)]
    assert VR.replay(T0, 1.0, 1.1, 0.75, both)["why"] == "손절"               # 같은 봉 = 손절 먼저
    late = [_b(T0 + k * H1) for k in range(241)]
    assert VR.replay(T0, 1.0, 1.1, 0.75, late)["why"] == "기한"
    assert VR.replay(T0 + H1, 1.0, 1.1, 0.75, hrs) is None


# ── 워커 ──
def _spike_ok(env):
    """d ≈ 12% 인 신호(첫 시도 가능) — 고가 1.55 · 종가 1.45 · 진행 중 봉 시가 1.45."""
    _spike(env["k"][("XUSDT", "1h")], 79, high=1.55, close=1.45)
    env["k"][("XUSDT", "1h")][-1].update(o=1.45, h=1.45, l=1.45, c=1.45)


def test_worker_first_attempt(env):
    _spike_ok(env)
    r = env["WK"].run_vsh_short_once()
    rs = [x for x in env["rows"]() if x[0] == "vshr"]
    assert r["r_first"] == 1 and len(rs) == 1
    m, sym, stt, ep, ets, _, _, sl, tp = rs[0]
    d = (1.55 * 1.05 - 1.45) / 1.45
    assert (sym, stt, ep, ets) == ("XUSDT", "OPEN", 1.45, T0 + H1) and abs(sl - 1.45 * (1 + d)) < 1e-9 and abs(tp - 1.45 * (1 - 2.5 * d)) < 1e-9
    assert {x[0] for x in env["rows"]()} == {"vsh", "vsh15", "vshr"}
    assert env["WK"].run_vsh_short_once().get("r_first", 0) == 0               # 다시 돌아도 안 엶


def test_worker_first_attempt_skips_wide_stop(env):
    r = env["WK"].run_vsh_short_once()                                         # 고정물 신호 = 손절폭 43% → 건너뜀
    assert r["r_skip"] == 1 and not [x for x in env["rows"]() if x[0] == "vshr"] and r["opened"] == 2


def _seed(env, sym="YUSDT", n=1, roi=-20.0, sig=None, status="CLOSED"):
    from app.workers.pump_flip_worker import _dt
    sig = T0 - 30 * H1 if sig is None else sig
    with env["Session"](env["eng"]) as db:
        for k in range(n):
            ent = sig + (1 + 5 * k) * H1
            db.add(env["Row"](mode="vshr", symbol=sym, side="SHORT", signal_ts=sig, entry_ts=ent, entry_price=Decimal("1"), sl_price=Decimal("1.1"),
                              tp_price=Decimal("0.75"), status=status, opened_at=_dt(ent),
                              **({"exit_reason": "손절", "roi_pct": Decimal(str(roi)), "exit_price": Decimal("1.1"), "closed_at": _dt(ent + 2 * H1)}
                                 if status == "CLOSED" else {})))
        db.commit()
    return sig


def _trigger(env, sym="YUSDT"):
    k = env["k"][(sym, "1h")]
    k[79].update(c=0.98, l=0.975)                                              # 마감 봉 T0: 종가 < 직전 3봉 저가 0.99
    k[-1].update(o=0.98, h=0.98, l=0.98, c=0.98)


def test_worker_retry_after_stop(env):
    sig = _seed(env)
    _trigger(env)
    r = env["WK"].run_vsh_short_once()
    rs = [x for x in env["rows"]() if x[0] == "vshr" and x[2] == "OPEN"]
    assert r["r_wait"] == 1 and r["r_retry"] == 1 and len(rs) == 1
    _, sym, _, ep, ets, _, _, sl, tp = rs[0]
    d = (1.01 * 1.005 - 0.98) / 0.98
    assert (sym, ep, ets) == ("YUSDT", 0.98, T0 + H1) and abs(sl - 0.98 * (1 + d)) < 1e-9 and abs(tp - 0.98 * (1 - 2.5 * d)) < 1e-9
    with env["Session"](env["eng"]) as db:
        assert {int(x.signal_ts) for x in db.query(env["Row"]).filter_by(mode="vshr")} == {sig}   # 같은 구간


def test_worker_no_retry_when_won_full_off_or_no_trigger(env):
    _seed(env, roi=5.0)
    _trigger(env)
    assert env["WK"].run_vsh_short_once().get("r_retry", 0) == 0               # 이긴 구간


@pytest.mark.parametrize("case", ["full", "off", "notrig", "expired"])
def test_worker_no_retry_cases(env, case):
    if case == "full":
        _seed(env, n=3)
    elif case == "expired":
        _seed(env, sig=T0 - 300 * H1)
    else:
        _seed(env)
    if case != "notrig":
        _trigger(env)
    if case == "off":
        env["set"]["vshr_mode"] = "off"
    r = env["WK"].run_vsh_short_once()
    assert r.get("r_retry", 0) == 0 and not [x for x in env["rows"]() if x[0] == "vshr" and x[2] == "OPEN"]
    if case == "off":
        assert r["opened"] == 2                                                # vsh·vsh15 는 그대로


def test_worker_open_episode_blocks_new_signal(env):
    _spike_ok(env)
    _seed(env, sym="XUSDT", status="OPEN", sig=T0 - 3 * H1)
    r = env["WK"].run_vsh_short_once()
    assert r.get("r_first", 0) == 0 and len([x for x in env["rows"]() if x[0] == "vshr"]) == 1 and r["opened"] == 2


def test_worker_closes_vshr_with_row_tp(env):
    from app.workers.pump_flip_worker import _dt
    ts = T0 - 10 * H1
    with env["Session"](env["eng"]) as db:
        db.add(env["Row"](mode="vshr", symbol="ZUSDT", side="SHORT", signal_ts=ts - H1, entry_ts=ts, entry_price=Decimal("10"), sl_price=Decimal("11"),
                          tp_price=Decimal("7.5"), status="OPEN", opened_at=_dt(ts)))
        db.commit()
    env["k"][("ZUSDT", "1h")] = [{"t": ts + i * H1, "o": 10, "h": 10.1, "l": 7.4 if i == 3 else 9.9, "c": 10, "v": 1} for i in range(4)]
    r = env["WK"].run_vsh_short_once()
    z = [x for x in env["rows"]() if x[1] == "ZUSDT"][0]
    assert r["closed"] == 1 and z[2] == "CLOSED" and z[5] == "익절" and abs(z[6] - ((10 - 7.5) / 10 * 200 - 0.4)) < 1e-6


def test_report_lists_vshr_and_no_order_imports():
    import ast, pathlib
    from app.services import pump_flip_daily_report as R
    assert "vshr" in R.MODES_H
    root = pathlib.Path(__file__).resolve().parents[1] / "app"
    mods = {n.module for n in ast.walk(ast.parse((root / "services/vsh_retry.py").read_text(encoding="utf-8"))) if isinstance(n, ast.ImportFrom)}
    assert mods == {"__future__", "app.services"}


def test_worker_retry_wait_ignores_new_signal_without_trigger(env):
    """재도전 대기 중 새 vsh 신호(재도전 봉 아님) → vshr 행 없음 (감사 지적 — 시험 누락)."""
    _seed(env, sym="XUSDT")
    _spike_ok(env)
    r = env["WK"].run_vsh_short_once()
    assert r.get("r_first", 0) == 0 and r.get("r_retry", 0) == 0 and r["opened"] == 2
    assert not [x for x in env["rows"]() if x[0] == "vshr" and x[2] == "OPEN"]


@pytest.mark.parametrize("n,roi", [(1, 5.0), (3, -20.0)])
def test_worker_new_episode_after_won_or_full(env, n, roi):
    """이긴 구간·3번 다 쓴 구간 뒤 새 신호 = 새 구간 첫 시도 (signal_ts 새로)."""
    _seed(env, sym="XUSDT", n=n, roi=roi)
    _spike_ok(env)
    r = env["WK"].run_vsh_short_once()
    assert r["r_first"] == 1
    with env["Session"](env["eng"]) as db:
        op = [x for x in db.query(env["Row"]).filter_by(mode="vshr", status="OPEN")]
        assert len(op) == 1 and int(op[0].signal_ts) == T0


def test_nonfinite_and_huge_inputs():
    """Gemini 심판: inf·NaN 이 손절·재도전을 속이지 않는다."""
    assert VR.first_levels(1.78e308, 1.79e308) is None and VR.retry_levels(1.78e308, 1.79e308) is None
    w = [_b(k * H1) for k in range(6)] + [_b(6 * H1, c=0.95, l=0.94)]
    w[1] = {**w[1], "h": float("nan")}
    assert VR.retry_trigger(w) is None
    w2 = [_b(k * H1) for k in range(6)] + [_b(6 * H1, c=0.95, l=0.94)]
    w2[4] = {**w2[4], "l": float("nan")}
    assert VR.retry_trigger(w2) is None
    s0 = T0 - 50 * H1
    assert VR.plan([_r(s0, s0 + H1, roi=float("nan"))], NOW) == {"kind": "free"}


def test_worker_vshr_failure_does_not_touch_vsh(env, monkeypatch):
    """vshr 처리 예외 → vsh·vsh15 는 그대로 기록 · r_fail 만 셈(종목 2개 모두 불림)."""
    _spike_ok(env)
    monkeypatch.setattr(env["WK"], "_retry_one", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    r = env["WK"].run_vsh_short_once()
    assert r["opened"] == 2 and r["r_fail"] == 2 and {x[0] for x in env["rows"]()} == {"vsh", "vsh15"}


def test_worker_off_still_closes_open_vshr(env):
    """vshr_mode=off 는 새 시도만 막는다 — 열린 vshr 행은 계속 청산(영원히 OPEN 방지, Claude가 정함)."""
    from app.workers.pump_flip_worker import _dt
    env["set"]["vshr_mode"] = "off"
    ts = T0 - 10 * H1
    with env["Session"](env["eng"]) as db:
        db.add(env["Row"](mode="vshr", symbol="ZUSDT", side="SHORT", signal_ts=ts - H1, entry_ts=ts, entry_price=Decimal("10"), sl_price=Decimal("11"),
                          tp_price=Decimal("7.5"), status="OPEN", opened_at=_dt(ts)))
        db.commit()
    env["k"][("ZUSDT", "1h")] = [{"t": ts + i * H1, "o": 10, "h": 11.2 if i == 2 else 10.1, "l": 9.9, "c": 10, "v": 1} for i in range(4)]
    r = env["WK"].run_vsh_short_once()
    assert r["closed"] == 1 and [x for x in env["rows"]() if x[1] == "ZUSDT"][0][5] == "손절"
