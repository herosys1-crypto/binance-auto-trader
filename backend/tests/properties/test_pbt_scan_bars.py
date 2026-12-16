"""Fix 563 속성 — 저장소 경로는 REST 경로가 신호를 낼 때 반드시 같은 입력(REST 봉·진행 중 봉)으로 판정하게 한다.

불변식
 I1 저장소가 REST 와 같고 REST 판정이 신호면 → ws 경로도 (REST 마감 봉, REST 진행 중 봉) 을 돌려준다(놓침 없음).
 I2 ws 경로가 진행 중 봉을 돌려주면 그 마감 봉·진행 중 봉은 REST 의 것과 같다(기록 입력 불변).
 I3 REST 호출 수 = 저장소가 모자란 종목 + 저장소 신호 종목 + 비교 종목 (그 밖엔 0).
"""
from hypothesis import given, settings, strategies as st

from app.services import scan_bars as SB
from app.services import ws_klines as K

T0 = 20800 * 86_400_000


class Store:
    def __init__(self, d):
        self.d = d

    def load(self, sym, iv):
        return self.d.get((sym, iv))


@st.composite
def _case(draw):
    iv = draw(st.sampled_from(["1h", "4h"]))
    step = K.STEP[iv]
    n_sym = draw(st.integers(1, 6))
    limit = draw(st.integers(5, 40))
    now = T0 + 200 * step + draw(st.integers(1, step - 1))
    live_t = K.last_closed_start(now, step) + step
    syms, rest, stored = [], {}, {}
    for i in range(n_sym):
        s = f"S{i}USDT"
        syms.append(s)
        n = draw(st.integers(1, 60))
        rows = []
        for k in range(n):
            o = draw(st.floats(1, 2))
            c = draw(st.floats(1, 2))
            rows.append([live_t - (n - 1 - k) * step, o, max(o, c) * 1.1, min(o, c) * 0.9, c, draw(st.floats(0, 50))])
        rest[s] = rows
        done, _ = SB.rest_bars(rows, step, now)
        kind = draw(st.sampled_from(["same", "same", "stale", "gap", "none"]))
        if kind == "stale":
            done = done[:-1]
        elif kind == "gap" and len(done) > 3:
            done = done[:1] + done[2:]
        if kind != "none":
            stored[(s, iv)] = K.pack(done)
    rule = draw(st.sampled_from(["up", "big", "never", "always"]))
    compare_n = draw(st.integers(0, 3))
    return iv, step, limit, now, syms, rest, stored, rule, compare_n


def _fires(rule):
    if rule == "up":
        return lambda d: d[-1]["c"] > d[-1]["o"]
    if rule == "big":
        return lambda d: (d[-1]["h"] - d[-1]["l"]) > 0.3
    return (lambda d: False) if rule == "never" else (lambda d: True)


@settings(max_examples=300, deadline=None)
@given(_case())
def test_ws_path_never_misses_and_keeps_inputs(case):
    iv, step, limit, now, syms, rest, stored, rule, compare_n = case
    fires = _fires(rule)
    calls = []

    def fetch(sym, i, lim, start):
        calls.append(sym)
        return rest[sym][-lim:]
    src = SB.Source("ws", fetch, now, "p", Store(stored), compare_n=compare_n)
    src.pick(syms)
    expect_calls = 0
    for s in syms:
        r_done, r_live = SB.rest_bars(rest[s][-limit:], step, now)
        mine = SB.fresh_closed(K.unpack(stored[(s, iv)]) if (s, iv) in stored else None, step, now, limit - 1)
        before = len(calls)
        done, live, used = src.window(s, iv, limit, fires=fires)
        # I2
        if live is not None:
            assert (done, live) == (r_done, r_live)
        # I1 — 저장소가 REST 와 같고 REST 판정이 신호면 진행 중 봉까지 받는다
        if mine is not None and mine == r_done[-len(mine):] and len(r_done) >= len(mine) and r_live is not None and fires(r_done[-len(mine):]):
            assert live == r_live and done == r_done
        # I3
        need_rest = mine is None or bool(fires(mine)) or s in src.sample
        expect_calls += need_rest
        assert (len(calls) - before) == int(need_rest) and used == need_rest
    assert len(calls) == expect_calls == src.stat["rest"]
