"""Fix 580 밀린 마감 봉 불변식 (Hypothesis) — 회차 전체(종목 고르기 포함), 세 워커(4h · 4hx · 1h).

마감 봉 응답이 얼마나 묵든, 어느 회차가 빠지든(3일 기한 안):
Q1 보유하다 청산된 종목(무장 끝남): 신호를 낼 수 있는 상태로 본 봉·사건(신호·진입·청산)·마지막 상태 = 같은 회차들이 돌고 자료가 다 제때 온 경우와 정확히 같다.
Q2 무장된 IDLE 종목: 판정한 봉 = 무장이 끝나기 전에 마감한 봉 전부, 시간순, 한 번씩. 무장이 끝난 뒤 마감한 봉은 없다.
Q3 끝남: 갚은 뒤에는 표시도 요청도 없다(끝난 무장을 되살리지 않는다).
"""
import pytest

hyp = pytest.importorskip("hypothesis")
from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from app.services import pump_flip as PF  # noqa: E402
from app.workers import pump_flip_worker as W  # noqa: E402
from tests.test_fix580_pump_flip_owed_bar import CLOSE, M15, NAMES, World  # noqa: E402

STALE = st.one_of(st.integers(0, 40), st.integers(41, 283))                  # 283회차 = 2.95일
DOWN = st.lists(st.tuples(st.integers(0, 283), st.integers(1, 24)), max_size=4).map(lambda xs: {a + i for a, n in xs for i in range(n)})


def _finish(w, rounds):
    assert w.state()["mode"] == "IDLE" and "owe" not in w.state()            # Q3
    w.cycle(CLOSE + rounds * M15 + w.tf + 60_000)
    assert w.calls == []
    return w.judged


def _stateful(w, sigs, wait):
    """IDLE → (sigs 봉) WATCH → wait 봉 뒤 SHORT. 재신호는 실제처럼 10일 막힘. wait=0 이면 같은 봉에서 진입."""
    def judge(state, b, p, tf_ms):
        s, ev, t = dict(state), [], b[-1]["t"]
        if s.get("mode", "IDLE") == "IDLE":
            if t - s.get("last_sig_t", 0) < p.cooldown_ms:                   # 재신호 제한 중 = 봐도 아무 일 없는 봉(세지 않는다)
                return s, ev
            w.judged.append(t)
            if t not in sigs:
                return s, ev
            s = {"mode": "WATCH", "sig_t": t, "last_sig_t": t, "bars": -1}
            ev.append({"type": "signal", "t": t})
        if s["mode"] == "WATCH":
            s["bars"] += 1
            if s["bars"] >= wait:
                s = {"mode": "SHORT", "entry": 1.0, "entry_t": t + tf_ms, "sl": 1.2, "tp": 0.5, "sig_t": s["sig_t"], "last_sig_t": s["sig_t"]}
                ev.append({"type": "open", "side": "SHORT", "price": 1.0, "t": t + tf_ms, "sl": 1.2, "tp": 0.5})
        return s, ev
    return lambda state, b, p, tf_ms=W.H4: judge(state, b, p, tf_ms)


def _after_exit(name, exit_k, stale_rounds, down, rounds, frozen, sigs, wait, exit2):
    """exit_k = 청산 15분봉이 마감 경계보다 몇 개 앞인가(0 = 경계에 딱 맞게 마감). exit2 = 새 진입의 익절이 닿는 15분봉. 반환 = (본 봉, 사건, 마지막 상태)."""
    with pytest.MonkeyPatch.context() as mp:
        w = World(mp, name, stale_until=CLOSE + stale_rounds * M15 + 30_000)
        w.frozen, evs = frozen, []
        w.exit_t = CLOSE - (exit_k + 1) * M15
        w.lows[CLOSE + exit2 * M15] = 0.4
        w.put({**w.state(), "last15": w.exit_t - 2 * M15, "last_sig_t": CLOSE - 13 * 86_400_000})
        mp.setattr(PF, "on_4h_close", _stateful(w, {CLOSE + k * w.tf for k in sigs}, wait))
        mp.setattr(W, "_record", lambda db, sym, ev, mode: evs.append((ev["type"], ev["t"], ev.get("entry_t"))))
        for k in range(rounds):
            if k not in down:
                w.cycle(CLOSE + k * M15 + 60_000)
        st_ = {k: v for k, v in w.state().items() if k not in ("last15", w.cur)}     # 커서는 새 신호 뒤 이어 본 만큼 다를 수 있다
        if st_["mode"] == "IDLE":
            _finish(w, rounds)
        return w.judged, evs, st_


@settings(max_examples=60, deadline=None)
@given(st.sampled_from(NAMES), st.integers(0, 6), STALE, DOWN, st.booleans(), st.sets(st.integers(-1, 4), max_size=3), st.integers(0, 3), st.integers(0, 300))
def test_after_exit_same_as_on_time_data(name, exit_k, stale_rounds, down, frozen, sigs, wait, exit2):
    down = {k for k in down if k < stale_rounds}
    rounds = stale_rounds + 2
    fresh = _after_exit(name, exit_k, 0, down, rounds, False, sigs, wait, exit2)
    assert fresh[0] and _after_exit(name, exit_k, stale_rounds, down, rounds, frozen, sigs, wait, exit2) == fresh


@settings(max_examples=60, deadline=None)
@given(st.sampled_from(NAMES), st.one_of(st.integers(1, 60 * 24), st.integers(1, 17).map(lambda h: 60 * 4 * h), st.integers(1, 60 * 72)), STALE, DOWN, st.booleans(), st.integers(0, 600))
def test_armed_idle_judges_exactly_bars_closed_before_arm_expiry(name, arm_min, stale_rounds, down, frozen, lag_s):
    with pytest.MonkeyPatch.context() as mp:
        w = World(mp, name, stale_until=CLOSE + stale_rounds * M15 + 30_000)
        w.frozen, w.lag = frozen, lag_s * 1000                               # 회차가 늦게 도착하는 시간(무장 남은 시간은 그때 읽는다)
        end = CLOSE + 60_000 + arm_min * 60_000                              # 무장이 끝나는 시각
        w.put({"mode": "IDLE", w.cur: CLOSE - 2 * w.tf, "last15": 0})
        sync = w.arm(end, mp)
        rounds = max(stale_rounds, arm_min // 15 + 1) + 2
        for k in range(rounds):
            if k and k in down and k < rounds - 1:                           # 첫 회차는 돈다(무장 끝을 적는다) · 마지막도
                continue
            now = CLOSE + k * M15 + 60_000
            sync(now)
            w.cycle(now)
        sync(end)
        got = _finish(w, rounds)
    assert got == list(range(CLOSE - w.tf, end // w.tf * w.tf, w.tf))        # Q2
