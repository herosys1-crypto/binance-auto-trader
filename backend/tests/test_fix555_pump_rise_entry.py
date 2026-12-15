"""Fix 555 — 급등 정점 1번·3번 자리에서 +3% 더 오른 뒤 지정가 SHORT 그림자(g4·h4) — 주문 없음."""
from __future__ import annotations

import pytest
from hypothesis import given, settings, strategies as st

from app.services import pump_flip_confirm as C
from app.workers import pump_flip_confirm_worker as CW
from test_fix543_pump_confirm import H1, T0, bar, env  # noqa: F401 — env = 워커 시험 고정물


def test_rise_fill_gap_wait_expire_break():
    r = [bar(0, 100, 101, 99, 100), bar(1, 100, 103.2, 99, 102), bar(2, 102, 104, 101, 103)]
    assert C.find_rise(T0, 100, r, 0.03, 72) == (T0 + H1, 103.0)               # 처음 닿은 봉 · 지정가
    assert C.find_rise(T0, 100, [bar(0, 100, 101, 99, 100), bar(1, 105, 106, 104, 105)], 0.03, 72) == (T0 + H1, 105)   # 위로 건너뛰어 열림 = 시가
    assert C.find_rise(T0, 100, [bar(0, 100, 103.5, 99, 101)], 0.03, 72) == (T0, 103.0)   # 진입 봉 안에서 닿아도 체결
    assert C.find_rise(T0, 100, [bar(0, 100, 101, 99, 100, done=False)], 0.03, 72) is None   # 아직
    assert C.find_rise(T0, 100, [bar(0, 100, 101, 99, 100), bar(1, 100, 104, 99, 100, done=False)], 0.03, 72) == (T0 + H1, 103.0)   # 진행 중 봉도 닿으면 체결
    flat = [bar(i, 100, 102, 98, 100) for i in range(5)]
    assert C.find_rise(T0, 100, flat, 0.03, 3) == "expired" and C.find_rise(T0, 100, flat[:2], 0.03, 3) is None
    assert C.find_rise(T0, 100, [bar(0, 100, 101, 99, 100), bar(2, 100, 104, 99, 100)], 0.03, 72) is None   # 빠진 봉 = 믿지 않음
    assert C.find_rise(T0, 100, [bar(0, 100, 101, 99, 100), bar(1, 300, 300, 299, 300)], 0.03, 72) == "void"
    for h in (102.9999999999485, 102.9999999999995, 102.99):
        assert C.find_rise(T0, 100, [bar(0, 100, h, 99, 100)], 0.03, 1) == "expired"                    # 지정가 미만 고가 = 체결 아님(Codex)
    assert C.find_rise(T0, 100, [bar(0, 100, 103.0, 99, 100)], 0.03, 72) == (T0, 103.0)                 # 100×1.03 의 부동소수 오차는 체결


def test_fill_bar_lows_do_not_take_profit():
    """체결 봉의 저가는 체결 전일 수 있다(Codex) → 그 봉에서는 익절 안 봄 · 손절은 봄."""
    rows = [bar(0, 100, 103.5, 80, 101), bar(1, 101, 102, 100, 101)]
    z = C.replay(103.0, 103 * 1.3, T0, rows, None, 2, fill_bar=True)
    assert z["status"] == "OPEN" and z["tp_n"] == 0
    assert C.replay(103.0, 103 * 1.3, T0, rows, None, 2)["tp_n"] >= 1                 # 옛 방식이면 체결 전 저가로 익절했을 것
    assert C.replay(103.0, 110.0, T0, [bar(0, 100, 111, 99, 101)], None, 2, fill_bar=True)["why"] == "손절"


def test_params_and_exits():
    p = C.Params()
    assert (p.r_up, p.r_wait_h, p.r_sl) == (0.03, 72, 0.30) and p.exits("g4") == p.exits("h4") == (0.125, 0.30)
    assert p.ext("g4") is None and p.ext("h4") is None and C.IND_ARMS["g4"] == C.IND_ARMS["h4"] == 2
    assert C.ARMS["g4"] is None and C.ARMS["h4"] == 0.03 and C.RISE_ARMS <= C.LADDER_ARMS
    q = C.Params.from_raw('{"r_up": 0.5, "r_wait_h": true, "r_sl": 0.1}')
    assert (q.r_up, q.r_wait_h, q.r_sl) == (0.03, 72, 0.1)


def _bars(moves):
    """무작위 1시간봉 — 시가·종가·윗꼬리·아랫꼬리 모두 임의(Gemini: 아랫꼬리 포함)."""
    px, r = 100.0, []
    for i, (a, b, d) in enumerate(moves):
        o = px; c = px * a ** 0.1; h = max(o, c) * (b ** 0.05 if b > 1 else 1.0); lo = min(o, c) * (d ** 0.1 if d < 1 else 1.0)
        r.append(bar(i, o, h, lo, c)); px = c
    return r, px


MOVE = st.tuples(st.floats(0.5, 2.0), st.floats(0.5, 2.0), st.floats(0.3, 1.5))


@settings(max_examples=200, deadline=None)
@given(st.lists(MOVE, min_size=1, max_size=30), st.floats(0.005, 0.3), st.integers(1, 40))
def test_rise_props(moves, up, wait):
    """체결가 ≥ 지정가 · 체결 봉 high ≥ 지정가 · 기다림 안 · 앞 봉들은 지정가에 안 닿음 · 봉을 뒤에 더 붙여도 이미 난 답은 그대로."""
    r, px = _bars(moves)
    z = C.find_rise(T0, 100.0, r, up, wait)
    if isinstance(z, tuple):
        k = (z[0] - T0) // H1
        L = float(f"{100 * (1 + up):.10g}")
        assert z[1] >= L and r[k]["h"] >= L and k < wait and all(x["h"] < L for x in r[:k])
        assert C.find_rise(T0, 100.0, r + [bar(len(r), px, px * 2, px, px)], up, wait) == z
    elif z == "expired":
        assert len(r) >= wait



@settings(max_examples=300, deadline=None)
@given(st.lists(MOVE, min_size=1, max_size=40), st.floats(0.05, 0.6))
def test_fill_bar_props(moves, slp):
    """fill_bar = 체결 봉에서는 익절·고점을 안 본다 ⇔ 체결 봉 저가를 진입가로 올린 것과 같은 답(고점 기록 제외) ·
    체결 봉만 있으면 익절 0 · 손실은 첫 증거금의 100% 를 넘지 않는 범위에서 손절가 기준 그대로(2배 격리 아님 — 기존 replay 와 같은 식)."""
    r, _ = _bars(moves)
    e = r[0]["o"]; sl = e * (1 + slp)
    a = C.replay(e, sl, T0, r, None, 2, fill_bar=True)
    r2 = [{**r[0], "l": max(r[0]["l"], e)}] + r[1:]
    b = C.replay(e, sl, T0, r2, None, 2)
    drop = lambda z: {k: v for k, v in z.items() if k != "peak"}   # noqa: E731
    assert drop(a) == drop(b)
    one = C.replay(e, sl, T0, r[:1], None, 2, fill_bar=True)
    assert one["tp_n"] == 0 and (one["status"] == "OPEN" or one["why"] == "손절")
    if a["why"] == "손절":
        assert a["roi"] <= -(slp * 100 * 2) + 1e-6 or r[(a["closed_ts"] - T0) // H1 - 1]["o"] > sl or a["tp_n"] > 0


def test_worker_rise_arm(env, monkeypatch):
    """1번 자리(지표 8개 약세 → 신호 봉 시가 100) 뒤 +3% 오른 103 에 지정가 → 2배·확장 없음·사다리(전량 익절가 아님)."""
    monkeypatch.setattr(C, "indicator_gate", lambda rows: {x["t"]: True for x in rows} | {T0 - H1: True})
    env["base"]()
    env["k"]["XUSDT"] = [bar(0, 100, 101, 99, 100), bar(1, 100, 103.5, 99, 103), bar(2, 103, 103, 90, 90), bar(3, 90, 97, 90, 96)]
    env["now"] = T0 + 2 * H1 + 1
    CW.run_pump_flip_confirm_once()
    g = env["rows"]()["cfm4hg4", "XUSDT"]
    assert (int(g.entry_ts), float(g.entry_price), g.status) == (T0 + H1, 103.0, "OPEN")
    assert float(g.sl_price) == pytest.approx(103 * 1.3) and float(g.tp_price) == pytest.approx(103 * 0.875)
    assert any("1번 자리 +3% 오른 뒤" in b for _, b in env["tg"])
    env["now"] = T0 + 4 * H1 + 1
    CW.run_pump_flip_confirm_once()
    g = env["rows"]()["cfm4hg4", "XUSDT"]
    assert g.status == "CLOSED" and g.exit_reason == "추적"                       # 사다리 TP1(90.125) 뒤 되돌림 — 전량 익절이었다면 「익절」


def test_worker_rise_arm_waits_past_base_window(env, monkeypatch):
    """1번 자리가 1차 기다림 끝 무렵에 나도 오른 뒤 갈래는 r_wait_h 만큼 더 판정 대상(1차 창 + 이틀이 지나도) · 끝나면 미진입 행."""
    monkeypatch.setattr(C, "indicator_gate", lambda rows: {T0 + 11 * H1: True})
    env["base"]()
    env["set"]["pumpflip_confirm_params"] = '{"wait_h": 12, "r_wait_h": 100}'
    env["k"]["XUSDT"] = [bar(i, 100, 101, 99, 100) for i in range(-500, 200)]
    env["now"] = T0 + 13 * H1 + 1
    CW.run_pump_flip_confirm_once()
    assert env["rows"]()["cfm4hg2", "XUSDT"].entry_ts == T0 + 12 * H1 and ("cfm4hg4", "XUSDT") not in env["rows"]()   # 자리는 났고 +3% 기다림
    env["now"] = T0 + 80 * H1 + 1                                               # 1차 창(12h + 이틀 = 60h)은 지남
    CW.run_pump_flip_confirm_once()
    assert ("cfm4hg4", "XUSDT") not in env["rows"]()
    from sqlalchemy.orm import Session                                          # 다른 갈래가 다 닫혀도(열린 형제 없음) 1차를 다시 찾아야 한다
    with Session(CW.SessionLocal().get_bind()) as db:
        for r in db.query(env["rows"]()["cfm4hg2", "XUSDT"].__class__).filter_by(status="OPEN").all():
            if r.mode != "shadow":
                r.status = "CLOSED"
        db.commit()
    env["now"] = T0 + 113 * H1 + 1
    CW.run_pump_flip_confirm_once()
    assert env["rows"]()["cfm4hg4", "XUSDT"].exit_reason == "미진입"
