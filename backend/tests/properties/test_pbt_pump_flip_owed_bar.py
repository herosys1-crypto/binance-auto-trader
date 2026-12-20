"""Fix 580 밀린 마감 봉 불변식 (Hypothesis) — 회차 전체(종목 고르기 포함), 세 워커(4h · 4hx · 1h).

마감 봉 응답이 얼마나 묵든, 어느 회차가 빠지든(3일 기한 안):
Q1 보유하다 청산된 종목(무장 끝남): 신호를 낼 수 있는 상태로 본 봉·사건(신호·진입·청산)·마지막 상태 = 같은 회차들이 돌고 자료가 다 제때 온 경우와 정확히 같다.
Q2 무장된 IDLE 종목: 판정한 봉 = 무장이 끝나기 전에 마감한 봉 전부, 시간순, 한 번씩. 무장이 끝난 뒤 마감한 봉은 없다.
Q3 끝남: 갚은 뒤에는 표시도 요청도 없다(끝난 무장을 되살리지 않는다).
"""
import pytest

hyp = pytest.importorskip("hypothesis")
from hypothesis import example, given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from app.services import pump_flip as PF  # noqa: E402
from app.workers import pump_flip_worker as W  # noqa: E402
from tests.test_fix580_pump_flip_owed_bar import CLOSE, M15, NAMES, World  # noqa: E402

STALE = st.one_of(st.integers(0, 40), st.integers(41, 283))                  # 283회차 = 2.95일
DOWN = st.lists(st.tuples(st.integers(0, 283), st.integers(1, 24)), max_size=4).map(lambda xs: {a + i for a, n in xs for i in range(n)})

ARM_S = st.one_of(st.integers(60, 72 * 3600), st.integers(1, 72).flatmap(lambda h: st.integers(-60, 660).map(lambda s: h * 3600 + s)))   # 절반은 마감 1분 전 ~ 11분 뒤에 끝남
LATE = st.one_of(st.just(0), st.integers(0, 839), st.integers(780, 839))      # 회차 시작이 늦은 시간(초) — 780~839 = 다음 마감 1분 전에 시작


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
@given(st.sampled_from(NAMES), ARM_S, STALE, DOWN, st.booleans(), st.integers(0, 600), LATE, st.booleans(), st.integers(0, 999), st.sampled_from([0, 0, 5, 3000]))
@example("4h", 4 * 3600 + 30, 0, set(), False, 70, 810, False, 0, 0)          # 마감 30초 전 시작 · 70초 뒤 차례 · 마감 30초 뒤 무장 끝(Fix 583)
@example("4hx", 4 * 3600 + 30, 16, set(), True, 70, 810, False, 0, 0)         # 응답이 묵어 그 회차에 다시 보는 경우
@example("1h", 3600 + 30, 4, set(), True, 70, 810, False, 0, 0)
@example("4h", 4 * 3600, 0, set(), False, 0, 839, False, 500, 3000)            # 목록을 읽고 무장 끝을 읽기 전에 마감·무장 끝
@example("1h", 3600 - 1, 0, set(), False, 0, 0, False, 700, 0)                 # 마감 0.3초 전에 무장 끝
def test_armed_idle_judges_exactly_bars_closed_before_arm_expiry(name, arm_s, stale_rounds, down, frozen, lag_s, late_s, busy, ms, gap):
    with pytest.MonkeyPatch.context() as mp:
        w = World(mp, name, stale_until=CLOSE + stale_rounds * M15 + 30_000)
        w.frozen, w.lag = frozen, lag_s * 1000                               # 회차가 늦게 도착하는 시간(무장 남은 시간은 그때 읽는다)
        first = CLOSE + 60_000 + late_s * 1000                              # 모든 회차가 late_s 만큼 늦게 시작
        end = max(CLOSE + arm_s * 1000, first + 1000) + ms                      # 무장이 끝나는 시각(첫 회차엔 살아 있다)
        if not busy:                                                         # busy = 첫 회차에 청산되는 종목
            w.put({"mode": "IDLE", w.cur: CLOSE - 2 * w.tf, "last15": 0})
        sync = w.arm(end, mp)
        rounds = max(stale_rounds, arm_s // 900 + 1) + 2
        for k in range(rounds):
            if k and k in down and k < rounds - 1:                           # 첫 회차는 돈다(무장 끝을 적는다) · 마지막도
                continue
            now = first + k * M15
            sync(now)
            w.gap = gap if k else 0                                          # 목록과 무장 끝 읽기 사이(첫 회차 뒤)
            w.cycle(now)
        sync(end)
        got = _finish(w, rounds)
    assert got == list(range(CLOSE - w.tf, end // w.tf * w.tf, w.tf))        # Q2


@settings(max_examples=80, deadline=None)
@given(st.sampled_from(NAMES), ARM_S, st.one_of(st.integers(0, 40), st.integers(0, 283)), STALE, DOWN, st.booleans(), LATE, st.integers(0, 999),
       st.sampled_from([0, 5, 3000]), st.sampled_from([0, 0, 3000]))
@example("4h", 4 * 3600, 15, 0, set(), False, 839, 500, 3000, 0)               # 마감 1초 전 회차에서 청산 · 목록을 읽고 무장 끝을 읽기 전에 마감·무장 끝(Fix 584)
@example("4hx", 4 * 3600, 15, 0, set(), False, 839, 500, 0, 3000)              # 회차 시각을 읽고 목록을 읽기 전
@example("1h", 3600, 3, 0, set(), False, 839, 500, 3000, 0)
@example("4h", 4 * 3600 - 1, 15, 0, set(), False, 839, 500, 3000, 0)          # 마감 0.5초 전에 끝난 무장 — 그 봉은 안 본다
def test_exit_in_any_round_judges_bars_closed_while_watched(name, arm_s, exit_k, stale_rounds, down, frozen, late_s, ms, gap, pre):
    """Q4 보유하다 어느 회차에 청산되든: 본 봉 = 청산 15분봉이 끝난 뒤(같은 시각 포함) 마감했고, 무장이 끝나기 전이거나 청산을 본 회차의 시각 전에 마감한 봉 전부, 시간순, 한 번씩."""
    with pytest.MonkeyPatch.context() as mp:
        w = World(mp, name, stale_until=CLOSE + stale_rounds * M15 + 30_000, entry_age=5 * 86_400_000)   # 보유 기한(10일)에 먼저 걸리지 않게
        w.frozen, w.exit_t = frozen, CLOSE + (exit_k - 1) * M15
        first = CLOSE + 60_000 + late_s * 1000
        end = max(CLOSE + arm_s * 1000, first + 1000) + ms
        sync, scan, late = w.arm(end, mp), w.r.scan_iter, [0]

        def scan_(pat):                                                      # 회차 시각을 읽고 목록을 읽기까지 late 만큼
            if ":arm:" in pat:
                w.now += late[0]
                late[0] = 0
                sync(w.now)
            return scan(pat)
        mp.setattr(w.r, "scan_iter", scan_)
        rounds, seen = max(stale_rounds, arm_s // 900 + 1, exit_k + 1) + 2, None
        for k in range(rounds):
            if k and k in down and k < rounds - 1:
                continue
            now = first + k * M15
            sync(now)
            w.gap, late[0] = (gap, pre) if k else (0, 0)
            w.cycle(now)
            if seen is None and now >= w.exit_t + M15:
                seen = now                                                   # 청산을 본 회차
        sync(end)
        got = _finish(w, rounds)
    lo, hi = -(-(w.exit_t + M15) // w.tf) * w.tf, max(end, seen) // w.tf * w.tf
    assert got == list(range(lo - w.tf, hi, w.tf))                           # 마감 시각이 [lo, hi] 인 봉
