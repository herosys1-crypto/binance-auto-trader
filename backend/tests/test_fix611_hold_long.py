"""Fix 611 1배·손절 없음 LONG 가상매매 — 경계값 · 워커 재시작 · 실패 · 주문 없음."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models.pump_flip_trade import PumpFlipTrade as Row
from app.services import hold_long as F
from app.workers import hold_long_worker as K

H, T0, APP = F.H1, 1_800_000_000_000 // F.H1 * F.H1, Path(__file__).resolve().parents[1] / "app"


def bar(k, o, h, l, c, qv=5e5):   # noqa: E741
    return {"t": T0 + k * H, "o": o, "h": h, "l": l, "c": c, "qv": qv}


def path(n=740, tail=(), jump=1.3, vol=5e6, low=1.0, flat_h=1.0):
    """n 개의 평평한 봉 → n 번째에 거래대금과 함께 터지는 봉(신호) → tail."""
    out = [bar(k, 1, flat_h, low, 1, 5e5) for k in range(n - 3)] + [bar(k, 1, flat_h, low, 1, vol) for k in range(n - 3, n)] + [bar(n, 1, jump, low, jump, vol)]
    return out + [bar(n + 1 + i, *x) for i, x in enumerate(tail)]


def go(b, held=(), ends=None, src=(), since=T0, upto=None, opens=None, btc=None):
    return F.walk(b, list(held), ends or {}, list(src), since, b[-1]["t"] if upto is None else upto, {x["t"]: x["o"] for x in b} if opens is None else opens,
                  {x["t"]: True for x in b} if btc is None else btc)


LAD = {m for m, g in F.LEGS.items() if isinstance(g, F.Ladder)}


def brief(w):
    """사다리가 아닌 세 방식만."""
    return [(e["kind"], e["mode"], (e["entry_t"] - T0) // H, e.get("why")) for e in w["events"] if e["mode"] not in LAD]


def ladder(w, mode):
    return [(e["kind"], e.get("step") or e.get("why"), round(e["price"], 4)) for e in w["events"] if e["mode"] == mode and e["kind"] != "open"]


def rest(w, skip=()):
    """사건을 행처럼 쌓아 아직 열린 것."""
    x = {}
    for e in w["events"]:
        if e["kind"] == "close": x.pop((e["mode"], e["entry_t"]), None)
        elif e["kind"] == "open": x[e["mode"], e["entry_t"]] = {"mode": e["mode"], "entry": e["entry"], "entry_t": e["entry_t"], "steps": 1}
        else: x[e["mode"], e["entry_t"]]["steps"] = e["step"]
    return list(x.values())


CALM = [(1.3, 1.31, 1.29, 1.3)]


def test_surge_start_opens_next_bar_and_takes_profit():
    w = go(path(tail=[*CALM * 3, (1.3, 2.0, 1.3, 1.9)]))
    assert brief(w) == [("open", F.START, 741, None), ("close", F.START, 741, "익절")] and [e for e in w["events"] if e["kind"] == "close" and e["mode"] == F.START][0]["price"] == pytest.approx(1.95) and w["events"][0]["entry"] == 1.3


def test_signal_boundaries():
    at = lambda b: F.signal(b, len(b) - 1)   # noqa: E731
    assert at(path()) and not at(path(jump=1.2999))                                       # 정확히 30%
    assert at(path(n=720)) and not at(path(n=719))                                        # 앞 720봉
    assert at(path(vol=2.5e6)) and not at(path(vol=2.4999e6))                             # 정확히 5배
    assert not at(path(low=1.3 / 3)) and at(path(low=1.3001 / 3))                         # 3배 미만
    assert not at(path(flat_h=1.3)) and at(path(flat_h=1.2999))                           # 앞 30일 고가를 넘어야
    b = path(); b = [{**x, "qv": x["qv"] / 6} for x in b]
    assert sum(x["qv"] for x in b[-24:]) < F.MIN_QV and not at(b)                          # 24시간 1천만


def test_btc_condition():
    b = path(tail=CALM)
    t = T0 + 740 * H
    assert go(b, btc={x["t"]: False for x in b})["events"] == []
    w = go(b, btc={x["t"]: True for x in b if x["t"] != t})
    assert w["events"] == [] and w["dropped_at"] == t                                     # 모르는 것을 거짓으로 보지 않는다
    c = [bar(k, 1, 1, 1, 1) for k in range(479)] + [bar(479, 1, 2, 1, 2)]
    assert F.btc_up(c, T0 + 999 * H) == {T0 + 479 * H: True} and F.btc_up(c[1:], T0 + 999 * H) == {}


def test_no_stop_even_at_minus_99_and_thirty_day_end():
    crash = [(1.3, 1.3, .01, .013)] + [(.013, .013, .013, .013)] * 718
    w = go(path(tail=crash))
    assert brief(w) == [("open", F.START, 741, None)] and not w["gap"]
    w = go(path(tail=[*crash, (.013, .02, .013, .02)]))
    assert brief(w)[1] == ("close", F.START, 741, "기한") and {(e["price"], e["end"]) for e in w["events"] if e["kind"] == "close"} == {(.02, T0 + 1461 * H)}
    assert F.net_pct(F.START, 1.3, .013, .5) == -100.0 and F.net_pct(F.START, 1, 1.5, .01) == pytest.approx(48.8)
    assert F.net_pct(F.START, 0, 1, 0) is None and F.net_pct(F.START, 1, float("nan"), 0) is None and F.net_pct("x", 1, 1, 0) is None


def test_entry_bar_take_profit_is_not_counted():
    assert brief(go(path(tail=[(1.3, 9, 1.3, 1.4), (1.4, 1.5, 1.4, 1.5)]))) == [("open", F.START, 741, None)]


def test_followers_copy_entries_one_at_a_time():
    b = path(n=700, jump=1.0, vol=5e5, tail=[(1, 1, 1, 1)] * 9 + [(1, 1.6, 1, 1)] + [(1, 1, 1, 1)] * 9)      # 710 번째 봉에서 +60%
    s = lambda m, k: {"mode": m, "entry": 1.0, "entry_t": T0 + k * H}   # noqa: E731
    src = [s("fc_l4", 705), s("fc_l4", 707), s("fc_l4", 711), s("fc_l3", 706), s("fc_l4", 715)]
    w = go(b, src=src)
    assert brief(w) == [("open", "fc_l4n", 705, None), ("open", "fc_l3n", 706, None), ("close", "fc_l4n", 705, "익절"), ("open", "fc_l4n", 711, None)]
    ends = {e["mode"]: e["end"] for e in w["events"] if e["kind"] == "close"}
    assert go(b, held=rest(w), ends=ends, src=src)["events"] == []                         # 다시 봐도 새 사건 없음(겹쳐서 건너뛴 707 도 되살아나지 않는다)
    assert go(b, src=[s("fc_l3", 721)], upto=T0 + 719 * H)["events"] == [] and brief(go(b, src=[s("fc_l3", 720)], upto=T0 + 719 * H)) == [("open", "fc_l3n", 720, None)]   # 아직 오지 않은 거래는 열지 않는다


def test_ladder_buys_more_on_the_way_down_then_sells_all():
    x = [(1.3, 1.3, 1.0, 1.05), (.9, 9, .7, .75), (.75, .8, .5, .6), (.6, 1.1, .6, 1.0)]
    w = go(path(tail=x))
    assert ladder(w, "ss_l1l") == [("add", 2, 1.04), ("add", 3, .78), ("add", 4, .52), ("close", "익절", round(F.average(w["events"][-1]["fills"]) * 1.5, 4))]
    assert [f[2] for f in w["events"][-1]["fills"]] == [1000, 2000, 3000, 4000]             # 742 봉 고가 9 는 더 산 봉이라 익절로 세지 않는다
    assert ladder(go(path(tail=[(1.3, 1.3, 1.0401, 1.1)])), "ss_l1l") == []                   # 20% 에 못 미치면 사지 않는다
    assert ladder(go(path(tail=[(1.3, 1.3, 1.2, 1.2), (.5, .6, .5, .5)])), "ss_l1l") == [("add", 2, .5), ("add", 3, .5), ("add", 4, .5)]   # 뛰어 내리면 그 시가에


def test_ladder_buys_more_on_the_way_up_and_time_out():
    b = path(n=700, jump=1.0, vol=5e5, tail=[(1, 1, 1, 1)] * 9 + [(1, 1.1, 1, 1.1), (1.25, 1.25, 1.2, 1.2), (1.2, 1.4, 1.2, 1.4)] + [(1.4, 1.4, 1.4, 1.4)] * 720)
    w = go(b, src=[{"mode": "fc_l3", "entry": 1.0, "entry_t": T0 + 705 * H}])
    assert ladder(w, "fc_l3l") == [("add", 2, 1.1), ("add", 3, 1.25), ("add", 4, 1.3), ("close", "기한", 1.4)]
    last = [e for e in w["events"] if e["mode"] == "fc_l3l"][-1]
    assert last["end"] == T0 + 1425 * H
    usdt, pct = F.ladder_pct(last["fills"], 1.4, lambda t: 0.01 if t == T0 + 705 * H else 0)
    assert usdt == pytest.approx(1000 * .4 + 2000 * (1.4 / 1.1 - 1) + 3000 * (1.4 / 1.25 - 1) + 4000 * (1.4 / 1.3 - 1) - 20 - 10) and pct == pytest.approx(usdt / 100)
    assert F.ladder_pct([(0, 1.0, 1000.0)], .001, lambda t: 1) == (-1000, -10) and F.ladder_pct([], 1, lambda t: 0) is None and F.ladder_pct([(0, 1, 1000.)], float("nan"), lambda t: 0) is None


def test_hole_missing_open_and_bad_input():
    b = path(tail=CALM * 5)
    w = go([x for x in b if x["t"] != T0 + 743 * H])
    assert brief(w) == [("open", F.START, 741, None)] and w["gap"]
    w = go(b[:741], opens={})
    assert w["events"] == [] and w["dropped_at"] == T0 + 740 * H
    assert go([x for x in b if x["t"] != T0 + 300 * H])["events"] == []                   # 앞 720봉이 이어지지 않으면 신호 없음
    with pytest.raises(ValueError):
        go(b, since=float(T0))
    with pytest.raises(ValueError):
        go(b, held=[{"mode": F.START, "entry": 1, "entry_t": T0}, {"mode": F.START, "entry": 1, "entry_t": T0 + H}])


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
    L = SimpleNamespace(db=sessionmaker(bind=eng), r=Redis(), bars=path(tail=CALM * 8), now=0, fail=set(), fund=[], sent=[], calls=[], status="TRADING", mode="shadow", btc=[], gone=4133404800000)
    L.btc = [bar(k, 1, 2, 1, 1 + k * 1e-6) for k in range(3000)]

    class BC:
        def __init__(self, **k): assert k == {"api_key": "", "api_secret": "", "is_testnet": False}
        def get_exchange_info(self):
            return {"symbols": [{"symbol": s, "quoteAsset": "USDT", "contractType": "PERPETUAL", "status": st, "underlyingType": "COIN", "onboardDate": T0, "deliveryDate": L.gone if s == "AUSDT" else 4133404800000}
                                for s, st in (("AUSDT", L.status), ("BTCUSDT", "TRADING"), ("ZUSDT", "TRADING"))]}
        def get_24hr_ticker(self): return [{"symbol": "AUSDT", "highPrice": "1.3", "lowPrice": "1", "quoteVolume": "5e7"}, {"symbol": "ZUSDT", "highPrice": "1.05", "lowPrice": "1", "quoteVolume": "5e7"}]
        def get_klines(self, *, symbol, interval, limit=0):
            L.calls.append(symbol)
            if symbol in L.fail: raise RuntimeError("x")
            return [[b["t"], b["o"], b["h"], b["l"], b["c"], 0, 0, b["qv"]] for b in (L.btc if symbol == "BTCUSDT" else L.bars) if b["t"] <= L.now][-limit:]
        def get_funding_rates(self, **k):
            if "fund" in L.fail: raise RuntimeError("x")
            return L.fund
    import app.integrations.binance.client as C
    import app.services.notification_service as NS
    monkeypatch.setattr(C, "BinanceClient", BC); monkeypatch.setattr(C, "get_ip_ban_remaining_sec", lambda: 0)
    monkeypatch.setattr(NS, "NotificationService", lambda db: SimpleNamespace(send_system_alert=lambda **k: L.sent.append(k)))
    monkeypatch.setattr(K, "SessionLocal", L.db); monkeypatch.setattr(K, "get_redis_client", lambda: L.r); monkeypatch.setattr(K.W, "_now_ms", lambda: L.now)
    monkeypatch.setattr(K.W, "_setting", lambda db, k, d: {K.S_MODE: L.mode}.get(k, d)); monkeypatch.setattr(K, "QUIET_H", 0)

    def at(k): L.now = T0 + k * H + 720_000; return K.run_hold_long_once()
    L.at, L.rows = at, lambda: L.db().query(Row).order_by(Row.entry_ts, Row.mode.desc(), Row.id).all()
    L.seat = lambda k: L.r.set(K.BAR_KEY, json.dumps({"last": T0 + k * H}))
    L.more = lambda n, x=(1.3, 1.3, 1.3, 1.3): [L.bars.append(bar(len(L.bars), *x)) for _ in range(n)]
    L.all = lambda: [(x.mode, (x.entry_ts - T0) // H, x.status, x.exit_reason) for x in L.rows()]; L.brief = lambda: [x for x in L.all() if x[0] not in LAD]

    def source(mode, k, px=1.3):
        with L.db() as db:
            db.add(Row(mode=mode, symbol="AUSDT", side="LONG", signal_ts=0, entry_ts=T0 + k * H, entry_price=px, sl_price=1, tp_price=2, status="OPEN", opened_at=K.W._dt(T0 + k * H))); db.commit()
    L.source = source
    return L


ONE = [("ss_l1x", 741, "OPEN", None)]


def test_worker_opens_once_and_reports(lab):
    lab.seat(739)
    s = lab.at(741)
    x = lab.rows()[0]
    assert (s["opened"], s["watch"], s["failed"], s["btc_up"]) == (2, 1, [], True) and lab.brief() == ONE and "ZUSDT" not in lab.calls
    assert (x.side, float(x.sl_price), float(x.tp_price)) == ("LONG", 0.0, 1.95) and "주문 없음" in lab.sent[0]["title"] and "손절 없음" in lab.sent[0]["body"]
    assert lab.at(741)["skipped"] == "done"
    lab.seat(739); lab.at(745)
    assert lab.brief() == ONE


def test_worker_first_run_and_lost_seat(lab):
    lab.at(743)
    assert lab.rows() == []                                                                # 첫 회차는 방금 마감된 봉부터
    lab.r.clear(); lab.source("ss_l1x", 100)
    with lab.db() as db:
        x = db.query(Row).one(); x.status, x.closed_at = "CLOSED", K.W._dt(T0 + 110 * H); db.commit()
    lab.at(744)
    assert lab.brief()[1:] == ONE and "되돌아" not in lab.sent[-1]["body"] and "지워져" in lab.sent[-1]["body"]


def test_worker_follows_fix610_even_if_it_writes_late(lab):
    lab.seat(744); lab.at(746); lab.source("fc_l3", 745)
    assert lab.at(746)["opened"] == 2 and {b[0] for b in lab.all()} == {"fc_l3", "fc_l3n", "fc_l3l"}
    assert lab.at(746)["skipped"] == "done" and lab.at(747)["opened"] == 0
    lab.source("fc_l4", 723)
    assert lab.at(747)["opened"] == 2 and lab.at(747)["skipped"] == "done"                  # 같은 종목이라도 새로 적힌 거래면 다시 본다
    lab.source("fc_l4", 700)
    assert lab.at(748)["opened"] == 0                                                      # 하루보다 늦은 것은 따라가지 않는다


def test_worker_failures_roll_back_and_retry(lab):
    lab.seat(739); lab.fail = {"AUSDT"}
    assert lab.at(741)["failed"] == ["AUSDT"] and lab.rows() == [] and json.loads(lab.r[K.BAR_KEY])["sym"] == {"AUSDT": T0 + 739 * H}
    lab.fail = {"BTCUSDT"}
    assert lab.at(742)["btc_up"] is None and lab.rows() == [] and json.loads(lab.r[K.BAR_KEY])["sym"] == {"AUSDT": T0 + 739 * H}
    lab.fail = set()
    assert lab.at(743)["opened"] == 2 and lab.brief() == ONE
    lab.bars[745:] = [bar(745, 1.3, 2, 1.3, 2), *[bar(k, 2, 2, 2, 2) for k in range(746, 749)]]; lab.fail = {"fund"}
    assert lab.at(746)["failed"] == ["AUSDT"] and lab.brief() == ONE
    lab.fail = set(); lab.fund = [{"fundingTime": T0 + 743 * H + 3, "fundingRate": "0.01"}]
    lab.at(747)
    assert lab.brief()[0] == ("ss_l1x", 741, "CLOSED", "익절") and float(lab.rows()[0].roi_pct) == pytest.approx(48.8)


def test_delisted_holes_and_off(lab):
    row = [{"id": 1, "mode": F.START, "entry": 1.0, "entry_t": T0}]
    z, far = T0 + 719 * H, T0 + 9999 * H
    flat = [bar(k, 1, 1, 1, 1) for k in range(5)]
    assert K.forced(row, set(), flat, False, T0 + 28 * H)[0]["why"] == "거래종료" and K.forced(row, set(), flat, False, T0 + 27 * H) == []
    assert K.forced(row, set(), flat[:2] + flat[3:], False, far)[0]["why"] == "봉빠짐" and K.forced(row, set(), flat, True, z + 24 * H)[0]["why"] == "봉빠짐"
    assert K.forced(row, set(), [], False, z + 167 * H) == [] and K.forced(row, set(), [], False, z + 168 * H)[0]["why"] == "확인불가"
    lab.seat(739); lab.at(741); lab.bars = lab.bars[:745]; lab.bars[-1].update(c=.5, l=.5); lab.status = "SETTLING"
    lab.at(769)
    assert lab.brief()[0][3] == "거래종료" and float(lab.rows()[0].roi_pct) == pytest.approx((.5 / 1.3 - 1) * 100 - .2, abs=.01)
    lab.mode = "off"; n = len(lab.calls)
    assert lab.at(770)["skipped"] == "off" and len(lab.calls) == n


def test_worker_keeps_the_ladder_in_one_row(lab):
    lab.bars = path(tail=[(1.3, 1.3, 1.2, 1.25), (1.25, 1.25, 1.0, 1.0), (1, 1, .7, .75), (.75, 1.6, .75, 1.5), (1.5, 1.5, 1.5, 1.5)]); lab.seat(739)
    row = lambda: [(int(x.hi7), round(float(x.tp_price), 4), x.status) for x in lab.rows() if x.mode == "ss_l1l"]   # noqa: E731
    lab.at(741); assert row() == [(1, 1.95, "OPEN")] and "1단계 1,000 USDT" in lab.sent[-1]["body"]
    lab.at(743); avg = 3000 / (1000 / 1.3 + 2000 / 1.04); assert row() == [(2, round(avg * 1.5, 4), "OPEN")] and "➕" in lab.sent[-1]["body"]
    n = len(lab.sent); lab.seat(741); lab.at(743); assert row()[0][0] == 2 and len(lab.sent) == n      # 두 번 처리해도 단계가 다시 늘지 않는다
    lab.fund = [{"fundingTime": T0 + 742 * H + 1800_000, "fundingRate": "0.01"}]
    lab.at(746)
    x = [r for r in lab.rows() if r.mode == "ss_l1l"][0]
    px = 6000 / (1000 / 1.3 + 2000 / 1.04 + 3000 / .78) * 1.5
    usdt = 1000 * (px / 1.3 - 1 - .002 - .01) + 2000 * (px / 1.04 - 1 - .002 - .01) + 3000 * (px / .78 - 1 - .002)
    assert (int(x.hi7), x.exit_reason) == (3, "익절") and float(x.roi_pct) == pytest.approx(usdt / 100, abs=.001) and "3단계까지" in lab.sent[-1]["body"]


def test_late_bars_widen_the_filter_and_holes_keep_the_seat(lab):
    t = [{"symbol": "AUSDT", "highPrice": "1.15", "lowPrice": "1", "quoteVolume": "5e7"}]
    assert K.watch_list(t, {"AUSDT"}) == [] and K.watch_list(t, {"AUSDT"}, K.PRE_LATE) == ["AUSDT"]
    lab.seat(739); lab.at(741); gone = lab.bars.pop(743)
    s = lab.at(746)
    assert s["gap"] == ["AUSDT"] and json.loads(lab.r[K.BAR_KEY])["sym"]["AUSDT"] == T0 + 740 * H
    lab.bars.insert(743, gone)
    assert lab.at(746)["gap"] == [] and json.loads(lab.r[K.BAR_KEY])["sym"] == {}


def test_no_order_code_and_wiring():
    for f in ("services/hold_long.py", "workers/hold_long_worker.py"):
        src = (APP / f).read_text(encoding="utf-8")
        for bad in ("place_order", "new_order", "create_order", "execution_service", "create_strategy_instance", "StrategyInstance", "decrypt"):
            assert bad not in src, (f, bad)
    from app.api.v1.strategy_activity import NOTE_KEYS, SHADOW_MODES
    from app.integrations.binance.weight_priority import is_low_priority
    assert all(m in SHADOW_MODES and NOTE_KEYS[m] == ("손절 없음 LONG",) for m in F.LEGS) and is_low_priority("hold_long") and max(map(len, F.LEGS)) <= 8
    s = (APP / "workers/scheduler_runner.py").read_text(encoding="utf-8")
    assert 'guarded_job("hold_long", 600, _hold_long)' in s and 'id="hold_long"' in s


def test_missing_btc_or_old_bar_never_stops_exits_and_keeps_the_signal(lab):
    """비트코인 봉이 비어도 청산·따라 열기는 계속한다 · 신호에 필요한 옛 봉이 비면 채워질 때까지 그 신호를 기다린다 (Codex 재검토)."""
    b = lab.btc; lab.source("ss_l1x", 736); lab.seat(739)
    lab.bars[743:] = [bar(743, 1.3, 2, 1.3, 2), *[bar(k, 2, 2, 2, 2) for k in range(744, 750)]]
    lab.btc = [x for x in b if x["t"] != T0 + 600 * H]
    s = lab.at(744)
    assert s["btc_up"] is None and lab.brief() == [("ss_l1x", 736, "CLOSED", "익절")] and [x[0] for x in lab.all()] == ["ss_l1x"]
    assert json.loads(lab.r[K.BAR_KEY])["sym"]["AUSDT"] == T0 + 739 * H
    lab.btc = b; gone = lab.bars.pop(300)
    lab.at(745)
    assert len(lab.all()) == 1 and json.loads(lab.r[K.BAR_KEY])["sym"]["AUSDT"] == T0 + 739 * H
    lab.bars.insert(300, gone); lab.at(746)
    assert ("ss_l1l", 741) in [x[:2] for x in lab.all()]


def test_coin_about_to_be_delisted_is_not_bought_and_is_sold_now(lab):
    """Fix 612: 거래 종료일이 잡히면 새로 사지도 더 사지도 않고, 열린 거래는 방금 마감한 봉의 종가로 나온다."""
    lab.seat(739); lab.source("fc_l3", 741); lab.at(741)
    assert {x[2] for x in lab.all()} == {"OPEN"} and len(lab.all()) == 5
    lab.bars[742].update(o=1.3, h=1.3, l=1.0, c=1.1); lab.gone = T0 + 900 * H                     # 이 봉에서 사다리 2단계(1.04)도 닿았다
    s = lab.at(743)
    assert s["ending"] == ["AUSDT"] and s["failed"] == [] and {x[3] for x in lab.all() if x[0] in F.LEGS} == {"폐지예정"}
    got = {x.mode: float(x.roi_pct) for x in lab.rows() if x.mode in F.LEGS}
    assert got["ss_l1x"] == pytest.approx((1.1 / 1.3 - 1) * 100 - .2, abs=.01)
    assert got["ss_l1l"] == pytest.approx((1000 * (1.1 / 1.3 - 1.002) + 2000 * (1.1 / 1.04 - 1.002)) / 100, abs=.01)     # 이미 닿은 단계는 손익에 넣는다
    n = len(lab.all()); lab.more(6); lab.at(746); assert len(lab.all()) == n                      # 다시 사지 않는다


def test_delisting_notice_before_entry_or_with_a_hole(lab):
    lab.gone = T0 + 900 * H; lab.seat(739); lab.at(741); assert lab.all() == []
    lab.gone = 4133404800000; lab.seat(739); lab.at(741); assert ONE[0] in lab.all()
    hole = lab.bars.pop(743); lab.gone = T0 + 900 * H
    lab.at(745); assert {x[2] for x in lab.all()} == {"OPEN"}                                     # 봉이 비면 그사이 익절을 알 수 없어 기다린다
    lab.bars.insert(743, hole); lab.at(746); assert {x[3] for x in lab.all()} == {"폐지예정"}


def test_ending_reads_only_real_dates():
    from app.services.delisting import NEAR, ending
    row = lambda **k: {"symbol": "A", "contractType": "PERPETUAL", "status": "TRADING", "deliveryDate": 2000, **k}   # noqa: E731
    assert ending({"symbols": [row()]}, 1000) == {"A": 2000} and ending({"symbols": [row()]}, 3000) == {"A": 2000}
    for bad in (row(deliveryDate=4133404800000), row(deliveryDate=1000 + NEAR), row(status="SETTLING"), row(contractType="CURRENT_QUARTER"), row(deliveryDate=None), row(deliveryDate=0), row(deliveryDate="2000"), row(deliveryDate=True)):
        assert ending({"symbols": [bad]}, 1000) == {}
    assert ending(None, 1) == {} == ending({}, 1)
