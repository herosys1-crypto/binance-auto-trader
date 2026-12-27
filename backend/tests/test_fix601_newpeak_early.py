"""Fix 601 — 사다리 1단계 「1번 신호 전 고점」. 시세는 가짜, 주문 경로는 Fix 599 시험 환경 그대로."""
import json

import pytest

from app.services import newpeak_early as E
from app.services import newpeak_ladder as L
from app.workers import newpeak_early_scan as ES
from tests.test_fix599_newpeak_live import MIN, T0, env, peak_then_turn  # noqa: F401

REAL_NAMES = ES.names
EARLY = {"npl_mode": "on", "npl_loss_breaker_usdt": "5000", "npl_first_early": "1"}


def bar(t, o, h, lo, c, qv=5e6):
    return {"t": t, "o": o, "h": h, "l": lo, "c": c, "qv": qv}


def pump4(end, mult=2.6, n=60, qv=5e6):
    """잔잔하다가 마지막 12봉에 mult 배 — 1번의 준비 조건."""
    out, c = [], 100.0
    for k in range(n):
        o = c
        c = o * (mult ** (1 / 12) if k >= n - 12 else (1.002 if k % 2 else 0.998))
        out.append(bar(end - (n - 1 - k) * L.H4, o, max(o, c) * 1.001, min(o, c) * 0.999, c, qv))
    return out


def hours(end, top=110.0, last=(108.0, 109.0, 104.0, 105.0), n=200):
    """마지막 봉이 꺾임. 그 앞 봉에서 최고가 top."""
    out = [bar(end - (n - 1 - k) * L.H1, 100, 101, 99, 100.5) for k in range(n)]
    out[-2] = bar(end - L.H1, 101, top, 100, 108)
    out[-1] = bar(end, *last)
    return out


def test_armed_is_strategy1_setup_without_the_turn():
    t = T0 - L.H4
    assert E.armed(pump4(t), t)
    assert not E.armed(pump4(t, mult=1.9), t)                    # 48시간 2배가 안 됨
    assert not E.armed(pump4(t, qv=1.6e6), t)                    # 24시간 거래대금 1천만 달러 미만
    assert not E.armed(pump4(t)[:-1], t)                         # 마지막 봉이 없음
    assert not E.armed([b for b in pump4(t) if b["t"] != t - 20 * L.H4], t)      # 빈 봉


@pytest.mark.parametrize("last,ok", [((108, 109, 104, 105), True), ((104, 109, 103, 107), False), ((112, 113, 108, 109), False)])
def test_turn_needs_red_bar_below_previous_close(last, ok):
    t = T0 - L.H1
    assert (E.turn(hours(t, top=115.0, last=last), t) is not None) is ok


def test_turn_needs_the_seven_day_high_within_three_hours():
    t = T0 - L.H1
    b = hours(t)
    assert E.turn(b, t) == {"ref": 110.0, "price": 105.0}
    b[60]["h"] = 111.0
    assert E.turn(b, t) is None
    assert E.turn(hours(t)[-167:], t) is None                    # 7일이 안 되면 신호 없음


@pytest.fixture
def early(env, monkeypatch):  # noqa: F811
    """T0 에 4시간봉이 막 마감 — 준비 완료. 첫 1시간봉은 T0 + 1시간에 마감."""
    env.q = {"4h": {"XUSDT": pump4(T0 - L.H4)}, "1h": {"XUSDT": hours(T0)}}
    env.calls, env.fail = [], set()

    def bars(cx, sym, interval, iv):
        env.calls.append((sym, interval))
        if (sym, interval) in env.fail:
            raise TimeoutError("x")
        return [b for b in env.q[interval].get(sym, []) if b["t"] + iv <= cx.now]
    monkeypatch.setattr(ES, "bars", bars)
    monkeypatch.setattr(ES, "names", lambda cx: sorted(env.q["4h"]))
    env.px = 105.0
    return env


def test_enters_stage1_before_strategy1_signal(early):
    early.put(**EARLY)
    early.now = T0 + 5 * MIN
    assert early.run()["errors"] == [] and not early.rows()      # 준비만 됨 — 아직 꺾임 없음
    early.now = T0 + L.H1 + MIN
    early.run()
    r = early.rows()[0]
    assert (r.stage, int(r.signal_ts), float(r.ref), float(r.signal_price), float(r.usdt)) == (1, T0, 110.0, 105.0, 100.0) and early.started == [1]
    for _ in range(3):
        early.now += MIN
        early.run()
    assert len(early.rows()) == 1 and early.started == [1]       # 같은 신호로 두 번 들어가지 않는다


def test_default_ignores_early_and_early_ignores_shadow(early):
    early.put(npl_mode="on", npl_loss_breaker_usdt="5000")
    early.now = T0 + L.H1 + MIN
    early.run()
    assert not early.rows() and not early.calls                  # 기본 = 지금 방식 — 조회도 안 한다
    early.put(npl_first_early="1")
    early.q["1h"] = {}
    early.signal()
    early.run()
    assert not early.rows()                                      # 켜면 그림자 신호는 쓰지 않는다


@pytest.mark.parametrize("over", [{"npl_mode": "shadow"}, {"npl_loss_breaker_usdt": "0"}, {"npl_first_early": "maybe"}])
def test_off_no_limit_or_bad_value_never_enters(early, over):
    early.put(**{**EARLY, **over})
    early.now = T0 + L.H1 + MIN
    assert early.run()["ok"] is False
    assert not early.rows() and not early.calls


def test_signal_before_switching_on_is_ignored(early):
    from datetime import datetime, timezone
    from app.models.system_setting import SystemSetting
    early.put(**EARLY)
    early.now = T0 + L.H1 + 10 * MIN
    with early.S() as db:
        db.get(SystemSetting, "npl_first_early").updated_at = datetime.fromtimestamp((T0 + L.H1 + 5 * MIN) / 1000, timezone.utc)
        db.commit()
    early.run()
    assert not early.rows()


@pytest.mark.parametrize("change", [{"npl_first_early": "0"}, {"npl_mode": "off"}])
def test_switched_off_while_scanning_leaves_nothing_behind(early, monkeypatch, change):
    early.put(**EARLY)
    early.now = T0 + L.H1 + MIN
    real = ES.signals

    def slow(cx, since):
        got = real(cx, since)
        assert got
        early.put(**change)
        return got
    monkeypatch.setattr(ES, "signals", slow)
    early.run()
    assert not early.rows() and not early.started


def test_empty_universe_and_broken_bar_are_retried(early):
    early.put(**EARLY)
    early.now = T0 + 5 * MIN

    class CX:
        bc = type("B", (), {"get_exchange_info": lambda s: None, "get_24hr_ticker": lambda s: None})()
    with pytest.raises(RuntimeError):
        REAL_NAMES(CX())
    early.q["4h"]["AUSDT"] = [{**b, "qv": "x"} for b in pump4(T0 - L.H4)]        # 한 종목의 깨진 값이 다른 종목을 막지 않는다
    early.run()
    early.now = T0 + L.H1 + MIN
    early.run()
    assert early.started == [1]


def test_loss_limit_blocks_new_money(early):
    early.put(**EARLY)
    early.loss = -5000.0
    early.now = T0 + L.H1 + MIN
    early.run()
    assert not early.rows() and not early.started


def test_fetch_failure_retries_then_gives_up_and_does_not_block_others(early):
    early.put(**EARLY)
    early.q["4h"]["AUSDT"] = pump4(T0 - L.H4)
    early.fail = {("AUSDT", "4h")}
    for k in range(8):
        early.now = T0 + (5 + k) * MIN
        early.run()
    assert early.calls.count(("AUSDT", "4h")) == ES.MAX_TRY and early.calls.count(("XUSDT", "4h")) == 1
    early.fail = {("XUSDT", "1h")}
    early.now = T0 + L.H1 + MIN
    early.run()
    assert not early.rows()
    early.fail = set()
    early.now += MIN
    early.run()
    assert early.started == [1]


def test_last_hour_of_the_window_uses_the_bar_before_it(early):
    """4시간봉이 새로 마감된 직후: 방금 끝난 1시간봉은 앞 4시간봉의 준비로 본다."""
    early.put(**EARLY)
    early.now = T0 + 5 * MIN
    early.run()
    early.q["1h"]["XUSDT"] = hours(T0 + 3 * L.H1)
    early.q["4h"]["XUSDT"] = pump4(T0 - L.H4) + [bar(T0, 260, 261, 100, 105)]      # 새 봉에서는 더 이상 준비가 아님
    early.now = T0 + L.H4 + MIN
    early.run()
    assert [int(r.signal_ts) for r in early.rows()] == [T0 + 3 * L.H1]
    assert json.loads(early.lock[ES.KEY])["armed"] == []


@pytest.mark.parametrize("state", [None, "{broken", "half"])
def test_boundary_signal_survives_restart_or_unfinished_scan(early, state):
    """재시작·Redis 유실·앞 구간을 덜 본 채 4시간 경계를 넘어도 마지막 1시간봉 신호를 놓치지 않는다 (Codex 지적)."""
    early.put(**EARLY)
    if state:
        early.lock[ES.KEY] = state if state != "half" else json.dumps({"bar": T0 - L.H4, "armed": [], "prev": [], "todo": ["XUSDT"], "tries": {}, "hour": 0, "res": {}})
    early.q["1h"]["XUSDT"] = hours(T0 + 3 * L.H1)
    early.q["4h"]["XUSDT"] = pump4(T0 - L.H4) + [bar(T0, 260, 261, 100, 105)]
    early.now = T0 + L.H4 + MIN
    early.run()
    assert [int(r.signal_ts) for r in early.rows()] == [T0 + 3 * L.H1]


def test_slot_freed_right_after_the_boundary_still_sees_the_signal(early):
    """다른 종목이 자리를 차지해 스캔을 못 하다가 경계 직후 비어도 놓치지 않는다 (Codex 지적)."""
    early.put(**EARLY)
    early.now = T0 + L.H1 + MIN
    early.run()                                                  # XUSDT 진입 — 자리 1개가 찼다
    n = len(early.calls)
    early.q["4h"]["YUSDT"] = pump4(T0 - L.H4) + [bar(T0, 260, 261, 100, 105)]
    early.q["1h"]["YUSDT"] = hours(T0 + 3 * L.H1)
    early.now = T0 + 3 * L.H1
    early.run()
    assert len(early.calls) == n                                 # 자리가 없으면 조회하지 않는다
    early.now = T0 + L.H4 + MIN
    early.close(5.0, False, minutes=4)                           # 이겨서 순환 끝
    early.run()
    early.now += MIN
    early.run()
    assert [(r.symbol, int(r.signal_ts)) for r in early.rows()] == [("XUSDT", T0), ("YUSDT", T0 + 3 * L.H1)]


def test_broken_redis_state_starts_over(early):
    early.put(**EARLY)
    early.lock[ES.KEY] = "{broken"
    early.now = T0 + L.H1 + MIN
    early.run()
    assert early.started == [1]


def test_next_stage_follows_the_same_gap_rule(early):
    early.put(**EARLY, npl_gap_2="25", npl_no_stop="0")
    early.now = T0 + L.H1 + MIN
    early.run()
    early.close(-25.2, True)
    early.run()
    peak_then_turn(early, T0 + 3 * L.H4, 140, 131)
    early.run()
    early.run()
    assert len(early.rows()) == 1                                # 105 × 1.25 = 131.25 아래
    peak_then_turn(early, T0 + 7 * L.H4, 150, 132)
    early.run()
    early.run()
    assert [r.stage for r in early.rows()] == [1, 2] and early.started == [1, 2]


def test_control_room_shows_the_switch():
    from app.services import auto_control as AC
    p = next(x for x in AC.panels() if x.fam == "npl") if not isinstance(AC.panels(), dict) else AC.panels()["npl"]
    c = next(x for x in p.ctls if x.key == "npl_first_early")
    assert (c.kind, c.default) == ("switch", "0")
