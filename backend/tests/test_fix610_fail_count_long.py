"""🔢 Fix 610 SHORT 두·세 번 실패 뒤 LONG (가상) — 판정과 워커."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models.pump_flip_trade import PumpFlipTrade as Row
from app.services import fail_count_long as F
from app.workers import fail_count_long_worker as K

H = F.H1
T0 = 1_790_000_000_000 // (24 * H) * (24 * H)
APP = Path(__file__).resolve().parents[1] / "app"
OLD = T0 - 400 * 24 * H


def bar(k, o, h, l, c, qv=1e6):   # noqa: E741
    return {"t": T0 + k * H, "o": o, "h": h, "l": l, "c": c, "qv": qv}


PATH = [(1, 3.2, 1, 3.1), (3.1, 3.15, 2.9, 3.0),          # 801 꺾임 → 802 탐색1 (3.0, 손절 3.45)
        (3.0, 3.5, 3.0, 3.5), (3.5, 4.0, 3.5, 3.9), (3.9, 3.9, 3.7, 3.7),      # 802 손절 · 804 꺾임 → 805 탐색2 (3.7, 손절 4.255)
        (3.7, 4.3, 3.7, 4.3), (4.3, 4.8, 4.2, 4.7), (4.7, 4.7, 4.5, 4.5),      # 805 손절 → 806 fc_l3 4.3 · 807 꺾임 → 808 탐색3 (4.5, 손절 5.175)
        (4.5, 5.2, 4.5, 5.2), (5.2, 5.3, 5.1, 5.3)]                            # 808 손절 → 809 fc_l4 5.2


def path(extra=(), flat=800):
    b = [bar(k, 1, 1, 1, 1) for k in range(flat)]
    return b + [bar(flat + i, *x) for i, x in enumerate([*PATH, *extra])]


def go(b, since=0, scouts=(), longs=(), upto=None, opens=None, young=False):
    return F.walk(b, list(scouts), list(longs), since, b[-1]["t"] if upto is None else upto, {x["t"]: x["o"] for x in b} if opens is None else opens, young)


def brief(w):
    n = lambda t: (t - T0) // H   # noqa: E731
    return [(e["kind"][0], e["mode"], n(e["entry_t"]), n(e["end"]) if e["kind"] == "close" else None) for e in w["events"]]


def test_two_and_three_failures_open_the_longs():
    w = go(path())
    assert brief(w) == [("o", "fc_s", 802, None), ("c", "fc_s", 802, 803), ("o", "fc_s", 805, None), ("c", "fc_s", 805, 806), ("o", "fc_l3", 806, None),
                        ("o", "fc_s", 808, None), ("c", "fc_s", 808, 809), ("o", "fc_l4", 809, None)]
    assert [e["entry"] for e in w["events"] if e["mode"] in F.LONGS.values()] == [4.3, 5.2] and not w["gap"] and w["dropped_at"] is None
    assert [round(e["price"], 4) for e in w["events"] if e["kind"] == "close"] == [3.45, 4.255, 5.175]


def test_long_exits_and_cost():
    w = go(path([(5.3, 7.3, 5.3, 7.2), (7.2, 8.7, 7.0, 8.6)]))
    got = {e["mode"]: (round(e["price"], 4), e["why"]) for e in w["events"] if e["kind"] == "close" and e["mode"] != "fc_s"}
    assert got == {"fc_l4": (7.28, "익절"), "fc_l3": (8.6, "익절")}
    w = go(path([(3.0, 9, 2.9, 3.0)]))                                                                     # 갭 하락은 시가에, 같은 봉이면 손절 먼저
    assert {e["mode"]: (e["price"], e["why"]) for e in w["events"] if e["kind"] == "close" and e["mode"] != "fc_s"} == {"fc_l3": (3.0, "손절"), "fc_l4": (3.0, "손절")}
    b = path([(5.3, 5.3, 5.3, 5.3)] * 340)
    assert {e["mode"]: ((e["end"] - e["entry_t"]) // H, e["why"]) for e in go(b)["events"] if e["kind"] == "close" and e["mode"] != "fc_s"} == {"fc_l3": (336, "기한"), "fc_l4": (336, "기한")}
    assert F.net_pct("fc_l3", 4, 5, .001) == pytest.approx(25 - .2 - .1) and F.net_pct("fc_s", 4, 5, .001) == pytest.approx(-25 - .2 + .1) and F.net_pct("fc_l3", 0, 5, 0) is None


def scout(k, top, why="손절", hold=1, entry=3.0):
    return {"entry": entry, "entry_t": T0 + k * H, "top": top, "end": T0 + (k + hold) * H, "why": why}


def test_a_win_or_time_out_resets_the_count():
    two = [scout(700, 2.0), scout(750, 2.5)]
    s = {"entry": 4.5, "entry_t": T0 + 808 * H, "top": 4.8, "end": None, "why": None}
    opened = lambda sc: [e["mode"] for e in go(path(), T0 + 808 * H, sc + [s])["events"] if e["kind"] == "open"]   # noqa: E731
    assert opened(two) == ["fc_l4"] and opened(two[1:]) == ["fc_l3"] and opened([]) == []
    assert opened([two[0], scout(750, 2.5, "익절")]) == [] and opened([scout(600, 1.5, "기한"), two[1]]) == ["fc_l3"] and opened([scout(600, 1.5), *two]) == []       # 네 번째부터는 세기만
    assert opened([scout(700, 2.0), scout(750, 2.5, "거래종료")]) == []


def test_next_scout_needs_a_higher_top_unless_the_chain_is_over():
    at = lambda sc: [x[2] for x in brief(go(path()[:805], T0 + 803 * H, sc, opens={T0 + 805 * H: 3.7})) if x[1] == "fc_s"]   # noqa: E731
    assert at([scout(802, 3.2)]) == [805] and at([scout(802, 4.0)]) == [] and at([scout(802, 3.9999)]) == [805]
    assert at([scout(802, 9.0, "익절")]) == [805]                                                          # 이긴 뒤에는 처음부터
    assert at([scout(805 - 720, 9.0)]) == [] and at([scout(805 - 721, 9.0)]) == [805]                      # 30일이 지나면 처음부터
    assert F.fails([scout(10, 1), scout(730, 2)]) == 2 and F.fails([scout(9, 1), scout(730, 2)]) == 1


def test_the_stop_bar_itself_can_be_the_next_signal():
    b = path()[:802] + [bar(802, 3.0, 3.6, 2.8, 2.95)]
    assert brief(go(b, opens={**{x["t"]: x["o"] for x in b}, T0 + 803 * H: 2.95})) == [("o", "fc_s", 802, None), ("c", "fc_s", 802, 803), ("o", "fc_s", 803, None)]


def test_missing_long_open_delays_the_stop_too():
    b = path()[:806]
    w = go(b)                                                                                              # 806 시가가 아직 없다
    assert brief(w)[-1] == ("o", "fc_s", 805, None) and w["dropped_at"] == T0 + 805 * H
    w = go(b, opens={**{x["t"]: x["o"] for x in b}, T0 + 806 * H: 4.3})
    assert brief(w)[-2:] == [("c", "fc_s", 805, 806), ("o", "fc_l3", 806, None)]
    assert go(b, opens={**{x["t"]: x["o"] for x in b}, T0 + 806 * H: float("nan")})["dropped_at"] == T0 + 805 * H


def test_holes_never_guess_a_close_and_never_erase_an_earlier_signal():
    b = path()
    gone = b[:808] + b[809:]
    w = go(gone, opens={x["t"]: x["o"] for x in b})
    assert w["gap"] and brief(w)[-1] == ("o", "fc_s", 808, None)
    assert brief(go([x for x in path([(5.2, 5.2, 5.2, 5.2)] * 3) if x["t"] != T0 + 811 * H])) == brief(go(b))
    w = go(path([(5.2, 5.2, 5.2, 5.2)] * 3)[:-2] + [bar(812, 1, 1, 1, 1)], T0 + 810 * H, [scout(802, 9.)], [{"mode": "fc_l3", "entry": 4.3, "entry_t": T0 + 806 * H}])
    assert w["gap"] and w["events"] == []


def test_signal_boundaries():
    sig = lambda b, young=False: F.signal(b, len(b) - 1, young)   # noqa: E731
    b = path()[:802]
    assert sig(b) and not sig(b[802 - 719:]) and sig(b[802 - 720:]) and sig(b[802 - 337:], True) and not sig(b[802 - 336:], True)
    q = lambda v: [{**x, "qv": v} for x in b]   # noqa: E731
    assert sig(q(F.MIN_QV / 24 * 1.0000001)) and not sig(q(F.MIN_QV / 24 * .9999999))
    low = lambda v: [{**x, "l": v} if i <= 800 else x for i, x in enumerate(b)]   # noqa: E731
    assert sig(low(.8)) and not sig(low(1.07))                                                              # 3.2 ÷ 1.07 < 3
    assert not sig(b[:-1] + [bar(801, 3.0, 3.15, 2.9, 3.0)]) and not sig(b[:-1] + [bar(801, 3.3, 3.3, 2.9, 3.1)])      # 음봉 · 앞 종가 아래
    assert sig(b[:-1] + [bar(801, 3.1, 3.1, 3.1, 3.1), bar(802, 3.1, 3.1, 2.9, 2.9)]) and not sig(b[:-1] + [bar(801, 3.1, 3.1, 3.1, 3.1), bar(802, 3.1, 3.1, 3.1, 3.1), bar(803, 3.1, 3.1, 2.9, 2.9)])


def test_wrong_times_are_refused_loudly():
    up = T0 + 809 * H
    for since, upto in ((float("nan"), up), (up, float(up)), (None, up)):
        with pytest.raises(ValueError):
            F.walk(path(), [], [], since, upto, {})
    with pytest.raises(ValueError):
        F.walk(path(), [{**scout(700, 1), "end": 1.5}], [], up, up, {})


class Redis(dict):
    def set(self, k, v): self[k] = v
    def setex(self, k, ttl, v): self[k] = v


@pytest.fixture
def lab(monkeypatch):
    eng = create_engine("sqlite://")
    from sqlalchemy import BigInteger
    from sqlalchemy.ext.compiler import compiles
    compiles(BigInteger, "sqlite")(lambda *a, **k: "INTEGER")
    Row.__table__.create(eng)
    L = SimpleNamespace(db=sessionmaker(bind=eng), r=Redis(), bars=path(), now=0, fail=set(), fund=[], sent=[], calls=[], status="TRADING", mode="shadow", listed=OLD, gone=4133404800000)

    class BC:
        def __init__(self, **k): assert k == {"api_key": "", "api_secret": "", "is_testnet": False}
        def get_exchange_info(self):
            return {"symbols": [{"symbol": s, "quoteAsset": "USDT", "contractType": "PERPETUAL", "status": st, "underlyingType": "COIN", "onboardDate": L.listed, "deliveryDate": L.gone if s == "AUSDT" else 4133404800000}
                                for s, st in (("AUSDT", L.status), ("ZUSDT", "TRADING"))]}
        def get_24hr_ticker(self): return [{"symbol": "AUSDT", "highPrice": "4.05", "lowPrice": "1", "quoteVolume": "5e7"}]
        def get_klines(self, *, symbol, interval, limit=0):
            L.calls.append((interval, limit))
            if interval in L.fail: raise RuntimeError("x")
            if interval == "1d": return [[0, 1, 1, 1, 1]]
            return [[b["t"], b["o"], b["h"], b["l"], b["c"], 0, 0, b["qv"]] for b in L.bars if b["t"] <= L.now][-limit:]
        def get_funding_rates(self, **k):
            if "fund" in L.fail: raise RuntimeError("x")
            return L.fund
    import app.integrations.binance.client as C
    import app.services.notification_service as NS
    monkeypatch.setattr(C, "BinanceClient", BC); monkeypatch.setattr(C, "get_ip_ban_remaining_sec", lambda: 0)
    monkeypatch.setattr(NS, "NotificationService", lambda db: SimpleNamespace(send_system_alert=lambda **k: L.sent.append(k)))
    monkeypatch.setattr(K, "SessionLocal", L.db); monkeypatch.setattr(K, "get_redis_client", lambda: L.r); monkeypatch.setattr(K.W, "_now_ms", lambda: L.now)
    monkeypatch.setattr(K.W, "_setting", lambda db, k, d: {K.S_MODE: L.mode}.get(k, d)); monkeypatch.setattr(K, "QUIET_H", 0)

    def at(k): L.now = T0 + k * H + 540_000; return K.run_fail_count_long_once()
    L.at, L.rows = at, lambda: L.db().query(Row).order_by(Row.entry_ts, Row.id).all()
    L.more = lambda n, c=5.3: [L.bars.append(bar(len(L.bars), c, c, c, c)) for _ in range(n)]
    L.brief = lambda: [(x.mode, (x.entry_ts - T0) // H, x.status, x.exit_reason) for x in L.rows()]
    return L


FULL = [("fc_s", 802, "CLOSED", "손절"), ("fc_s", 805, "CLOSED", "손절"), ("fc_l3", 806, "OPEN", None), ("fc_s", 808, "CLOSED", "손절"), ("fc_l4", 809, "OPEN", None)]


def test_worker_counts_hour_by_hour_and_survives_losing_redis(lab):
    for k in range(801, 810):
        if k == 806:
            seat = lab.r[K.BAR_KEY]; lab.r.clear(); lab.r[K.BAR_KEY] = seat
        s = lab.at(k)
        assert s["failed"] == [] and s["gap"] == []
    assert lab.brief() == FULL and s["held"] == 1
    x = [r for r in lab.rows() if r.mode == "fc_l3"][0]
    assert (x.side, float(x.entry_price), float(x.sl_price), float(x.tp_price)) == ("LONG", 4.3, 3.225, 8.6)
    assert [float(r.hi7) for r in lab.rows() if r.mode == "fc_s"] == [3.2, 4.0, 4.8] and all(r.side == "SHORT" and float(r.roi_pct) == pytest.approx(-15.2, abs=.01) for r in lab.rows() if r.mode == "fc_s")
    assert len(lab.sent) == 2 and all("주문 없음" in m["title"] and "세기" not in m["body"] for m in lab.sent)       # 세기용 SHORT 은 알리지 않는다


def test_worker_catches_up_in_one_go_with_the_same_rows(lab):
    lab.r[K.BAR_KEY] = json.dumps({"last": T0 + 799 * H})
    assert lab.at(809)["opened"] == 5 and lab.brief() == FULL
    lab.r[K.BAR_KEY] = json.dumps({"last": T0 + 799 * H}); lab.at(809)
    assert lab.brief() == FULL


def test_worker_failure_keeps_everything_together(lab):
    lab.r[K.BAR_KEY] = json.dumps({"last": T0 + 799 * H}); lab.fail = {"fund"}
    assert lab.at(806)["failed"] == ["AUSDT"] and lab.rows() == []
    lab.fail = set()
    assert lab.at(809)["opened"] == 5 and lab.brief() == FULL


def test_worker_waits_for_the_long_open_price(lab):
    b = lab.bars; lab.bars = b[:805]; lab.r[K.BAR_KEY] = json.dumps({"last": T0 + 799 * H})
    lab.bars = b[:806]
    s = lab.at(806)
    assert lab.brief() == [FULL[0], ("fc_s", 805, "OPEN", None)] and json.loads(lab.r[K.BAR_KEY])["sym"]["AUSDT"] == T0 + 804 * H and s["failed"] == []
    lab.bars = b
    lab.at(809)
    assert lab.brief() == FULL


def test_funding_sign_and_take_profit(lab):
    lab.r[K.BAR_KEY] = json.dumps({"last": T0 + 799 * H}); lab.at(809)
    lab.bars += [bar(810, 5.3, 7.3, 5.3, 7.2)]; lab.bars += [bar(811, 7.2, 7.2, 7.2, 7.2)]
    lab.fund = [{"fundingTime": T0 + 810 * H + 3, "fundingRate": "0.01"}]
    lab.at(811)
    x = [r for r in lab.rows() if r.mode == "fc_l4"][0]
    assert x.exit_reason == "익절" and float(x.roi_pct) == pytest.approx(40 - .2 - 1, abs=.01)


def test_delisted_coin_keeps_the_loss(lab):
    lab.r[K.BAR_KEY] = json.dumps({"last": T0 + 799 * H}); lab.at(809); lab.bars += [bar(810, 4.4, 4.4, 4.4, 4.4)]; lab.status = "SETTLING"; lab.fail = {"1h"}
    assert lab.at(836)["failed"] == ["AUSDT"] and lab.brief() == FULL
    lab.fail = set()
    assert lab.at(837)["closed"] == 2 and {r.exit_reason for r in lab.rows() if r.mode != "fc_s"} == {"거래종료"}
    assert float([r for r in lab.rows() if r.mode == "fc_l4"][0].roi_pct) == pytest.approx((4.4 / 5.2 - 1) * 100 - .2, abs=.01)


def test_unreadable_delisted_coin_and_lost_funding(lab):
    row = [{"id": 1, "mode": "fc_l3", "entry": 4.0, "entry_t": T0, "end": None}]
    z = T0 + 335 * H
    assert K.forced(row, set(), [bar(5, 4, 5, 4, 4.4)], True, z + 23 * H) == [] and K.forced(row, set(), [bar(5, 4, 5, 4, 4.4)], True, z + 24 * H)[0]["why"] == "봉빠짐"
    assert K.forced(row, set(), [], False, z + 167 * H) == [] and K.forced(row, set(), [], False, z + 168 * H)[0]["why"] == "확인불가"
    assert K.forced(row, {("fc_l3", T0)}, [], True, z + 999 * H) == []
    lab.r[K.BAR_KEY] = json.dumps({"last": T0 + 799 * H}); lab.at(809); lab.status = "SETTLING"; lab.fail = {"1h"}
    lab.at(806 + 335 + 168); lab.at(809 + 335 + 168 + 1)
    assert all(r.exit_reason == "확인불가" and r.roi_pct is None for r in lab.rows() if r.mode != "fc_s")


def test_a_hole_keeps_the_seat_and_off_stops(lab):
    lab.r[K.BAR_KEY] = json.dumps({"last": T0 + 800 * H}); gone = lab.bars.pop(300)
    s = lab.at(802)
    assert (s["opened"], s["gap"]) == (0, ["AUSDT"]) and json.loads(lab.r[K.BAR_KEY])["sym"]["AUSDT"] == T0 + 800 * H
    lab.bars.insert(300, gone)
    assert lab.at(802)["opened"] == 1
    lab.mode = "off"; n = len(lab.calls)
    assert lab.at(803)["skipped"] == "off" and len(lab.calls) == n


def test_young_coin_is_judged_after_two_weeks_only(lab):
    for flat, n in ((336, 1), (334, 0)):
        lab.bars = path(flat=flat); lab.listed = T0; lab.r.clear(); lab.r[K.BAR_KEY] = json.dumps({"last": T0 + flat * H})
        before = len(lab.rows()); lab.at(flat + 2)
        assert len(lab.rows()) - before == n


def test_no_order_code_wiring_and_fix607_unchanged():
    for f in ("services/fail_count_long.py", "workers/fail_count_long_worker.py"):
        src = (APP / f).read_text(encoding="utf-8")
        for bad in ("place_order", "new_order", "create_order", "execution_service", "create_strategy_instance", "StrategyInstance", "decrypt"):
            assert bad not in src, (f, bad)
    from app.api.v1.strategy_activity import NOTE_KEYS, SHADOW_MODES
    from app.integrations.binance.weight_priority import is_low_priority
    from app.services import tier_flip as T
    assert is_low_priority("fail_count_long") and all(m in SHADOW_MODES and m in NOTE_KEYS and len(m) <= 8 for m in F.LEGS)
    assert 'id="fail_count_long"' in (APP / "workers/scheduler_runner.py").read_text(encoding="utf-8")
    assert not set(F.LEGS) & set(T.LEGS) and T.levels("tf_s1", 100) == T.levels(T.LEGS["tf_s1"], 100) == pytest.approx((115, 80))


def test_a_long_open_that_never_comes_keeps_the_stop_without_a_long():
    """손절 다음 봉이 영영 안 오면 12시간 기다린 뒤 손절만 남기고 LONG 은 열지 않는다 (교차 감사)."""
    s = [{"entry": 3.7, "entry_t": T0 + 805 * H, "top": 4.0, "end": None, "why": None}]
    b = [x for x in path([(5.2, 5.2, 5.2, 5.2)] * 12) if x["t"] != T0 + 806 * H]
    at = lambda k: go([x for x in b if x["t"] <= T0 + k * H], T0 + k * H, [scout(802, 3.2), *s], opens={x["t"]: x["o"] for x in b})   # noqa: E731
    assert at(817)["events"] == [] and at(817)["dropped_at"] == T0 + 805 * H
    assert brief(at(818)) == [("c", "fc_s", 805, 806)] and at(818)["events"][0]["why"] == "손절" and at(818)["dropped_at"] is None


def test_a_close_across_missing_bars_is_left_out_of_the_score(lab):
    """빠진 봉 사이에 손절됐을 수 있다 → 마지막 종가로 이익을 적지 않고 성적에서 뺀다 (Codex 검토)."""
    row = [{"id": 1, "mode": "fc_l3", "entry": 4.0, "entry_t": T0, "end": None}]
    late = T0 + 999 * H
    assert K.forced(row, set(), [bar(0, 4, 4, 4, 4), bar(1, 4, 4, 4, 4)], False, late)[0]["why"] == "거래종료"
    assert K.forced(row, set(), [bar(0, 4, 4, 4, 4), bar(2, 6, 6, 6, 6)], False, late)[0]["why"] == "봉빠짐"
    lab.r[K.BAR_KEY] = json.dumps({"last": T0 + 799 * H}); lab.at(809); lab.more(361); lab.bars = [b for b in lab.bars if b["t"] != T0 + 815 * H]
    lab.at(1169)
    x = [r for r in lab.rows() if r.mode != "fc_s"]
    assert len(x) == 2 and all(r.status == "CLOSED" and r.exit_reason == "봉빠짐" and r.roi_pct is None for r in x)


def test_worker_looks_back_when_redis_lost_the_seat(lab):
    """처리 위치를 잃어도 이미 세던 기록이 있으면 12시간을 되돌아본다 (Codex 검토)."""
    for k in range(801, 804):
        lab.at(k)
    lab.r.clear()
    lab.at(809)
    assert lab.brief() == FULL


def test_coin_about_to_be_delisted_opens_nothing_and_leaves_the_long(lab):
    """Fix 612: 거래 종료일이 잡히면 새 탐색·LONG 을 열지 않고, 열린 LONG 은 방금 마감한 봉의 종가로 나온다. 세기용 SHORT 은 그대로 둔다."""
    for k in range(801, 807):
        lab.at(k)
    before = lab.brief(); assert ("fc_l3", 806, "OPEN", None) in before
    lab.gone = T0 + 900 * H; s = lab.at(807)
    assert s["ending"] == ["AUSDT"] and ("fc_l3", 806, "CLOSED", "폐지예정") in lab.brief() and len(lab.brief()) == len(before)
    x = [r for r in lab.rows() if r.mode == "fc_l3"][0]
    assert float(x.exit_price) == lab.bars[806]["c"] and x.roi_pct is not None
    lab.more(12); lab.at(len(lab.bars) - 1); assert len(lab.brief()) == len(before)


def test_delisting_notice_blocks_the_long_when_the_scout_stops(lab):
    for k in range(801, 806):
        lab.at(k)
    lab.gone = T0 + 900 * H; lab.at(806)
    assert [x for x in lab.brief() if x[0] != "fc_s"] == [] and lab.brief()[1][2:] == ("CLOSED", "손절")
