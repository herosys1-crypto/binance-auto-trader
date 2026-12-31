"""Fix 605 — 새 최고점 사다리 「OBV 가 25% 이상 줄었을 때만 진입」. 시세는 가짜, 주문 경로는 Fix 599 시험 환경 그대로."""
import os

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.services import newpeak_ladder as L
from app.services import newpeak_live as N
from app.workers import newpeak_live_worker as LW
from tests.test_fix599_newpeak_live import ON, T0, env, peak_then_turn  # noqa: F401

SIG = T0 - L.H4


@pytest.fixture(autouse=True)
def fresh():
    LW._OBV.clear(); LW._TOLD.clear()


def tape(end, tail, n=90):
    """n-20 봉까지 잔잔 → 폭등 → 마지막 봉들의 (종가, 거래대금)."""
    cs = [(100 + (k % 2) * .1, 1e4) for k in range(n - len(tail))] + tail
    out, prev = [], 100.0
    for k, (c, q) in enumerate(cs):
        out.append({"t": end - (n - 1 - k) * L.H4, "o": prev, "h": max(prev, c) * 1.001, "l": min(prev, c) * .999, "c": c, "qv": q})
        prev = c
    return out


UP = [(100 + 10 * k, 1e6 * (100 + 10 * k)) for k in range(1, 11)]                   # 10봉 연속 상승, 봉마다 1e6 개
HOLD = UP + [(195, 1e6 * 195)]                                                      # 1/10 되돌림
BROKE = UP + [(195, 1e6 * 195), (190, 1e6 * 190), (185, 1e6 * 185)]                 # 3/10 되돌림


def test_drop_is_the_share_given_back():
    assert N.obv_drop(tape(SIG, HOLD), SIG) == pytest.approx(.1, abs=.002)
    assert N.obv_drop(tape(SIG, BROKE), SIG) == pytest.approx(.3, abs=.003)
    assert N.obv_drop(tape(SIG, UP), SIG) == 0


def test_unknown_is_never_a_number():
    b = tape(SIG, BROKE)
    assert N.obv_drop(b[:-1], SIG) is None                                          # 신호 봉이 아직 없음
    assert N.obv_drop([x for x in b if x["t"] != SIG - 30 * L.H4], SIG) is None     # 가운데 빈 봉
    assert N.obv_drop(b[-42:], SIG) is None                                         # 7일이 안 됨
    for bad in (None, float("nan"), -1.0):
        assert N.obv_drop(b[:-5] + [{**b[-5], "qv": bad}] + b[-4:], SIG) is None
    assert N.obv_drop(b[-60:], SIG) == pytest.approx(.3, abs=.003)                  # 새로 상장 — 있는 만큼으로
    assert N.obv_drop([], SIG) is None


def test_new_listing_with_its_low_on_the_first_bar_uses_the_real_drop():
    b = tape(SIG, BROKE)[-43:]; b[0] = {**b[0], "l": 1.0}
    assert N.obv_drop(b, SIG) == pytest.approx(.3, abs=.003)
    b = tape(SIG, HOLD)[-43:]; b[0] = {**b[0], "l": 1.0}
    assert N.obv_drop(b, SIG) == pytest.approx(.1, abs=.002)


def test_future_bars_are_ignored():
    b = tape(SIG, BROKE)
    assert N.obv_drop(b + [{"t": SIG + L.H4, "o": 1, "h": 9e9, "l": 1, "c": 5, "qv": 9e12}], SIG) == N.obv_drop(b, SIG)


def _study(b):
    """시험 코드(drop4)와 같은 식 — 판정이 갈리면 과거 시험이 실주문을 말해 주지 못한다."""
    h, lo, c, q = (np.array([x[k] for x in b], "f8") for k in ("h", "l", "c", "qv")); v = q / c; i = len(b) - 1
    s = max(1, i - 41); p = s + int(np.argmax(h[s:i + 1])); w = max(1, p - 42); a = w + int(np.argmin(lo[w:p + 1]))
    o = np.cumsum(np.sign(c[a:i + 1] - c[a - 1:i]) * v[a:i + 1]); m = o.max()
    return (m - o[-1]) / max(m, 1e-9) if m > 0 else 1.0


@settings(max_examples=int(os.environ.get("NPL_EXAMPLES", "150")), deadline=None)
@given(st.lists(st.tuples(st.floats(-.3, .4), st.floats(1e3, 1e9)), min_size=90, max_size=110), st.floats(1e-6, 1e4))
def test_matches_the_study_and_is_scale_free(moves, k):
    b, p = [], 100.0
    for j, (r, q) in enumerate(moves):
        c = p * (1 + r); b.append({"t": SIG - (len(moves) - 1 - j) * L.H4, "o": p, "h": max(p, c) * 1.001, "l": min(p, c) * .999, "c": c, "qv": q}); p = c
    d = N.obv_drop(b, SIG)
    assert d is not None and d >= 0 and d == pytest.approx(_study(b), rel=1e-6, abs=1e-6)
    assert N.obv_drop([{**x, "qv": x["qv"] * k} for x in b], SIG) == pytest.approx(d, rel=1e-6, abs=1e-6)       # 거래량 단위와 무관


# ───── 워커 ─────
def test_off_by_default_and_never_asks_for_bars(env, monkeypatch):
    monkeypatch.setattr(LW.N, "obv_drop", lambda *a: pytest.fail("꺼져 있으면 계산하지 않는다"))
    env.put(**ON); env.signal(); env.run()
    assert env.started == [1]


@pytest.mark.parametrize("tail,go", [(HOLD, False), (BROKE, True)])
def test_first_stage_waits_for_obv_to_break(env, tail, go):
    env.put(**ON, npl_obv_drop_pct="25"); env.signal(); env.bars = tape(SIG, tail)
    env.run(); env.run()
    assert env.started == ([1] if go else []) and len(env.rows()) == int(go)
    assert len([x for x in env.tg if "OBV 되돌림" in x]) == int(not go)               # 거른 것은 한 번만 알린다


def test_unknown_obv_does_not_enter_but_is_retried(env):
    env.put(**ON, npl_obv_drop_pct="25"); env.signal(); env.run()
    assert not env.started and "계산하지 못해" in env.tg[-1]
    env.bars = tape(SIG, BROKE); env.now += 60_000; env.run()
    assert env.started == [1]


def test_a_failing_symbol_does_not_block_the_next(env, monkeypatch):
    real = LW.Ctx.bars4
    def bars(s, sym, start):
        if sym == "AUSDT":
            raise TimeoutError("x")
        return real(s, sym, start)
    monkeypatch.setattr(LW.Ctx, "bars4", bars)
    env.put(**ON, npl_obv_drop_pct="25"); env.signal("AUSDT"); env.signal("BUSDT"); env.bars = tape(SIG, BROKE); env.run()
    assert [r.symbol for r in env.rows()] == ["BUSDT"] and env.started == [1]


@pytest.mark.parametrize("d,n", [(.249, 0), (.25, 1), (None, 0)])
def test_next_stage_uses_the_same_filter(env, monkeypatch, d, n):
    """들고 있는 동안의 추가 진입도 거른다. 이미 연 포지션은 건드리지 않는다."""
    env.put(**ON); env.signal(); env.run(); env.put(npl_obv_drop_pct="25")
    monkeypatch.setattr(LW.N, "obv_drop", lambda b, t: d)
    peak_then_turn(env, T0 + 2 * L.H4, 140, 130); env.run(); env.run()
    assert len(env.added) == n and len(env.rows()) == 1 + n and env.rows()[0].status == "OPEN" and not env.rows()[0].over


def test_a_filtered_signal_never_ends_the_cycle_and_a_later_bar_can_pass(env, monkeypatch):
    """손절 뒤 기다리는 순환 — 거른 신호는 그대로 두고, 다음에 꺾인 봉에서 OBV 가 줄었으면 들어간다."""
    env.put(**ON, npl_obv_drop_pct="0"); env.signal(); env.run(); env.close(-25.2, True); env.run(); env.put(npl_obv_drop_pct="25")
    d = {"v": .1}; monkeypatch.setattr(LW.N, "obv_drop", lambda b, t: d["v"])
    peak_then_turn(env, T0 + 2 * L.H4, 140, 130); env.run(); env.run()
    assert len(env.rows()) == 1 and not env.rows()[0].over and env.started == [1]
    env.bars.append({"t": env.bars[-1]["t"] + L.H4, "o": 130, "h": 131, "l": 124, "c": 125}); env.now += L.H4; env.px, d["v"] = 125.0, .4
    env.run(); env.run()
    assert env.started == [1, 2] and env.rows()[1].stage == 2


def test_an_already_waiting_entry_is_kept(env):
    env.put(**ON, npl_entry_up_1="5"); env.signal(); env.run()
    assert env.rows()[0].status == "WAIT"
    env.put(npl_obv_drop_pct="25"); env.px = 105.0; env.run()
    assert env.started == [1]                                                       # 「새 신호부터」 — 기다리던 것은 그대로


@pytest.mark.parametrize("bad", ["", " ", "abc", "-1", "101", "nan"])
def test_a_strange_value_stops_new_money(env, bad):
    env.put(**ON, npl_obv_drop_pct=bad); env.signal(); env.bars = tape(SIG, BROKE)
    assert env.run()["ok"] is False and not env.started and not env.rows()


def test_the_control_room_shows_the_setting():
    from app.services import auto_control as AC
    src = open(AC.__file__, encoding="utf-8").read()
    assert src.count('"npl_obv_drop_pct"') == 1 and N.SETTINGS[N.S_OBV][0] == "0"
