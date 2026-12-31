"""Fix 606 극단 급등 따라가기 LONG 가상매매 — 규칙 경계 · 워커(가짜 거래소) · 주문 없음."""
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models.pump_flip_trade import PumpFlipTrade as Row
from app.services import surge_follow as F
from app.workers import surge_follow_worker as K

APP = Path(__file__).resolve().parents[1] / "app"
T0 = 1_800_000_000_000 // K.D1 * K.D1 - 10 * K.D1


def bar(k, o, h, l, c, qv=2e5):
    return {"t": T0 + k * F.M15, "o": o, "h": h, "l": l, "c": c, "qv": qv}


def rally(n=720, last=60, top=3.3):
    """평평하다가 끝 last 봉 동안 top 배까지 물결치며 오른다."""
    out, p = [], 1.0
    for k in range(n):
        j = k - (n - last)
        c = 1.0 if j < 0 else 1 + (top - 1) * ((j + 1) / last) + 0.03 * math.sin(j)
        out.append(bar(k, p, max(p, c) * 1.004, min(p, c) * 0.996, c))
        p = c
    return out


@pytest.fixture
def wide(monkeypatch):
    """다섯 지표 범위를 활짝 열고 본 칸만 남긴다."""
    import dataclasses
    m = dataclasses.replace(F.MAIN, box=((-1e9, 1e9),) * 5)
    monkeypatch.setattr(F, "MAIN", m)
    monkeypatch.setattr(F, "TIERS", {F.MODE: m})


def test_numbers_are_the_preregistered_ones():
    assert (F.N7, F.NEED, F.MIN_QV, F.HOLD, F.COST) == (672, 701, 1e7, 192, 0.2)
    m = F.MAIN
    assert (m.side, m.basis, m.lo, m.hi, m.sl, m.tp) == (1, "up", 2.0, 4.0, 0.12, 0.36)
    assert dict(zip(F.KEYS, m.box)) == {"pb": (92.0392, 114.5810), "rsi": (71.2646, 87.8809), "cci": (114.7697, 183.7629), "hist": (0.3967, 1.5709), "dif": (1.4441, 5.7073)}
    assert {k: (t.side, t.basis, t.lo, t.hi, t.sl, t.tp) for k, t in F.TIERS.items() if k != F.MODE} == {
        "srg_up1": (-1, "up", 0.5, 1.0, 0.05, 0.10), "srg_up4": (1, "up", 4.0, 1e9, 0.12, 0.36), "srg_dn1": (1, "down", 0.3, 0.5, 0.12, 0.24),
        "srg_dn2": (1, "down", 0.5, 0.7, 0.12, 0.36), "srg_dn3": (1, "down", 0.7, 1.0, 0.12, 0.36)}
    assert all(len(k) <= 8 and len(t.box) == 5 and all(a < b for a, b in t.box) for k, t in F.TIERS.items())


def test_stage_volume_and_history_edges(wide):
    b = rally()
    end = b[-1]["t"]
    assert F.signal_times(b, end, end, F.MAIN) == [end]
    assert F.signal_times(b[20:], end, end, F.MAIN) == [] and F.signal_times(b[19:], end, end, F.MAIN) == [end]      # 700봉 / 701봉
    assert F.signal_times(b[:300] + b[301:], end, end, F.MAIN) == []                          # 봉 하나 빠짐
    assert F.signal_times([dict(x, qv=1e7 / 96 * 0.99) for x in b], end, end, F.MAIN) == []
    lo = min(x["l"] for x in b[-672:])
    def sig(x): return F.signal_times(x, end, end, F.MAIN)
    assert F.signal_times(b, end, end, F.MAIN, []) == [] and F.signal_times(b, end, end, F.MAIN, [(end, end + 1)]) == [end]      # 기간 제한
    for mult, hit in ((3.0001, True), (2.999, False), (4.999, True), (5.0, False)):
        c = lo * mult
        x = b[:-1] + [dict(b[-1], c=c, h=max(c, b[-1]["o"]) * 1.001, l=min(c, b[-1]["o"]) * 0.999)]
        assert (sig(x) == [end]) is hit, mult


@pytest.mark.parametrize("key", range(5))
def test_every_indicator_must_be_inside(key):
    import dataclasses
    b = rally()
    end = b[-1]["t"]
    box = [(-1e9, 1e9)] * 5
    box[key] = (1e8, 1e9)
    assert F.signal_times(b, end, end, dataclasses.replace(F.MAIN, box=tuple(box))) == []


def test_short_tier_is_the_mirror():
    t = F.TIERS["srg_up1"]
    assert F.levels(100.0, t) == pytest.approx((105, 90))
    f = lambda *x: F.replay(100.0, T0, list(x), T0 + 300 * F.M15, t)
    assert f(bar(0, 100, 106, 89, 100))["price"] == pytest.approx(105) and f(bar(0, 100, 101, 99, 100), bar(1, 120, 121, 119, 120))["price"] == 120
    assert f(bar(0, 100, 101, 89, 95))["why"] == "익절" and F.net_pct(100, 90, 0.01, -1) == pytest.approx(10 - 0.2 + 1)


def test_hot_spans_edges():
    def b4(k, h=1.0, l=1.0, c=1.0, qv=1e7 / 6): return {"t": T0 + k * F.H4, "o": c, "h": h, "l": l, "c": c, "qv": qv}
    flat = [b4(k) for k in range(42)]
    end = T0 + 43 * F.H4
    assert F.hot_spans(flat + [b4(42, h=2.0)]) == [(end, end + 7 * K.D1)] and F.hot_spans(flat + [b4(42, h=1.99, c=1.5)]) == []
    assert F.hot_spans(flat + [b4(42, l=0.6, c=0.6)]) == [(end, end + 7 * K.D1)] and F.hot_spans(flat + [b4(42, l=0.61, c=0.61)]) == []
    assert F.hot_spans(flat[1:] + [b4(42, h=2.0)]) == [] and F.hot_spans(flat[:9] + flat[10:] + [b4(42, h=2.0), b4(43, h=2.0)]) == []
    assert F.hot_spans([dict(x, qv=1.0) for x in flat] + [b4(42, h=2.0)]) == []


def test_replay_exits():
    e = T0
    f = lambda *x: F.replay(100.0, e, list(x), e + 300 * F.M15)
    r = f(bar(0, 100, 140, 87, 100))
    assert (r["why"], r["price"], r["end"]) == ("손절", 88.0, e + F.M15)                # 같은 봉이면 손절
    assert f(bar(0, 100, 101, 99, 100), bar(1, 80, 81, 79, 80))["price"] == 80            # 갭 하락 = 시가
    assert f(bar(0, 100, 101, 99, 100), bar(1, 150, 151, 149, 150))["price"] == pytest.approx(136)
    flat = [bar(k, 100, 101, 99, 100 + k / 1000) for k in range(192)]
    r = f(*flat)
    assert r["why"] == "기한" and r["price"] == pytest.approx(100.191) and r["end"] == e + 192 * F.M15
    assert not F.replay(100.0, e, flat, e + 190 * F.M15)["closed"]
    assert F.replay(100.0, e, [dict(bar(0, 100, 101, 80, 90), qv=float("nan"))], e)["closed"]      # 거래대금만 깨진 봉은 청산을 막지 않는다
    assert F.net_pct(100, 136, 0.01) == pytest.approx(36 - 0.2 - 1)


def test_candidates_and_bars():
    t = lambda s, hi, lo, qv: {"symbol": s, "highPrice": str(hi), "lowPrice": str(lo), "quoteVolume": str(qv)}
    d = {k: {"lo": 1.0, "hi": 1.5, "hot": False} for k in "ABCEFG"}
    d["E"], d["G"]["hot"] = {"lo": 5.0, "hi": 9.0, "hot": False}, True
    got = K.candidates([t("G", 1.2, 1, 1e8), t("A", 3, 2, 1e8), t("B", 1.9, 1.5, 1e8), t("C", 9, 1, 1e6), t("D", 9, 1, 1e8), t("X", 9, 1, 1e8), t("E", 3, 1, 1e8), t("F", 2, 1, 1e8), {"symbol": "A", "highPrice": "x"}], set("ABCDEFG"), d)
    assert got == (["A", "E", "F", "G"], ["D"])                                        # 3배 닿은 A·E 가 앞
    k = lambda h, l: [0, 1, h, l, 1]
    assert K.day_range([k(1, 1)] * 9 + [k(2, 1)] + [k(1, 1)] * 5)["hot"] and not K.day_range([k(1, 1)] * 3 + [k(2, 1)] + [k(1, 1)] * 17)["hot"]
    assert K.day_range([k(1, 1)] * 9 + [k(1, .6)])["hot"] and not K.day_range([k(1, 1)] * 9 + [k(1, .61)])["hot"] and K.day_range([]) is None
    raw = [[T0, "1", "2", "0.5", "1.5", "9", T0 + 1, "77"], [T0 + F.M15, "1.5", "2", "1", "1", "9", 0, "5"], ["x"], None]
    b, o = K.to_bars(raw, T0 + F.M15 + 5)
    assert [x["t"] for x in b] == [T0] and b[0]["qv"] == 77 and o == {T0: 1.0, T0 + F.M15: 1.5}


def test_funding_window():
    rows = [{"fundingTime": T0, "fundingRate": "0.5"}, {"fundingTime": T0 + 3_600_007, "fundingRate": "0.01"}, {"fundingTime": T0 + 7_200_003, "fundingRate": "0.02"}, {"fundingTime": T0 + 10_800_000, "fundingRate": "9"}]
    assert K.funding_sum(rows, T0, T0 + 7_200_000) == pytest.approx(0.03) and K.funding_sum(None, T0, T0 + 1) == 0


class Redis(dict):
    def set(self, k, v): self[k] = v
    def setex(self, k, ttl, v): self[k] = v


@pytest.fixture
def lab(monkeypatch, wide):
    eng = create_engine("sqlite://")
    from sqlalchemy import BigInteger
    from sqlalchemy.ext.compiler import compiles
    compiles(BigInteger, "sqlite")(lambda *a, **k: "INTEGER")
    Row.__table__.create(eng)
    L = SimpleNamespace(db=sessionmaker(bind=eng), r=Redis(), bars=rally(), now=0, fail=set(), fund=[], qv4="1", sent=[], calls=[], status="TRADING", mode="shadow")

    class BC:
        def __init__(self, **k): assert k == {"api_key": "", "api_secret": "", "is_testnet": False}
        def get_exchange_info(self): return {"symbols": [{"symbol": "AUSDT", "quoteAsset": "USDT", "contractType": "PERPETUAL", "status": L.status, "underlyingType": "COIN"}, {"symbol": "BUSDT", "quoteAsset": "USDT", "contractType": "PERPETUAL", "status": "TRADING", "underlyingType": "COIN"}]}
        def get_24hr_ticker(self): return [{"symbol": "AUSDT", "highPrice": "3.4", "lowPrice": "1", "quoteVolume": "5e7"}]
        def get_klines(self, *, symbol, interval, limit=0, start_time=None):
            L.calls.append((interval, start_time))
            if interval in L.fail: raise RuntimeError("x")
            if interval == "1d": return [[0, 1, 1, "0.99", 1]]
            if interval == "4h": return [[t, 1, 1, 1, 1, 0, 0, L.qv4] for t in range(L.now // F.H4 * F.H4 - 98 * F.H4, L.now + 1, F.H4)]
            return [[b["t"], b["o"], b["h"], b["l"], b["c"], 0, 0, b["qv"]] for b in L.bars if b["t"] <= L.now and (start_time is None or b["t"] >= start_time)][-1000:]
        def get_funding_rates(self, **k):
            if "fund" in L.fail: raise RuntimeError("x")
            return L.fund
    import app.integrations.binance.client as C
    import app.services.notification_service as NS
    monkeypatch.setattr(C, "BinanceClient", BC); monkeypatch.setattr(C, "get_ip_ban_remaining_sec", lambda: 0)
    monkeypatch.setattr(NS, "NotificationService", lambda db: SimpleNamespace(send_system_alert=lambda **k: L.sent.append(k)))
    monkeypatch.setattr(K, "SessionLocal", L.db); monkeypatch.setattr(K, "get_redis_client", lambda: L.r); monkeypatch.setattr(K.W, "_now_ms", lambda: L.now)
    monkeypatch.setattr(K.W, "_setting", lambda db, k, d: {K.S_MODE: L.mode}.get(k, d))
    monkeypatch.setattr(K, "QUIET_H", 0)

    def at(k): L.now = T0 + k * F.M15 + 120_000; return K.run_surge_follow_once()
    L.at, L.rows = at, lambda: L.db().query(Row).order_by(Row.id).all()
    L.more = lambda *p: [L.bars.append(bar(len(L.bars), *x)) for x in p]
    return L


def test_worker_opens_holds_and_closes(lab):
    lab.more((3.3, 3.31, 3.29, 3.3))                                                  # 720번 봉 = 아직 안 끝난 진입 봉
    s = lab.at(720)
    assert (s["opened"], s["held"], s["failed"]) == (1, 1, [])
    x = lab.rows()[0]
    assert (x.mode, x.side, x.status, x.signal_ts, x.entry_ts) == ("surge15", "LONG", "OPEN", T0 + 719 * F.M15, T0 + 720 * F.M15)
    assert float(x.entry_price) == 3.3 and float(x.sl_price) == pytest.approx(2.904) and float(x.tp_price) == pytest.approx(4.488)
    assert lab.at(720)["skipped"] == "done" and len(lab.rows()) == 1
    lab.more((3.3, 4.6, 3.3, 4.5), (4.5, 4.5, 4.5, 4.5))
    lab.fund = [{"fundingTime": T0 + 721 * F.M15 + 3, "fundingRate": "0.002"}]
    lab.fail = {"fund"}
    assert lab.at(722)["failed"] == ["AUSDT"] and lab.rows()[0].status == "OPEN" and json.loads(lab.r[K.BAR_KEY])["sym"] == {"AUSDT": T0 + 719 * F.M15}      # 펀딩을 모르면 안 닫고 자리도 안 옮긴다
    lab.fail = set()
    s = lab.at(722)
    x = lab.rows()[0]
    assert s["closed"] == 1 and x.exit_reason == "익절" and float(x.roi_pct) == pytest.approx(36 - 0.2 - 0.2, abs=1e-3)
    assert len(lab.sent) == 2 and all("주문 없음" in m["title"] for m in lab.sent)


def test_worker_catches_up_and_never_duplicates(lab):
    lab.more((3.3, 3.31, 3.29, 3.3)); lab.at(720)
    lab.more((3.3, 3.31, 2.8, 2.9), (3.3, 3.3, 3.3, 3.3), (3.3, 3.3, 3.3, 3.3), (3.3, 3.3, 3.3, 3.3))
    s = lab.at(724)
    a = [(x.entry_ts, x.status) for x in lab.rows()]
    assert s["closed"] == 1 and a[0][1] == "CLOSED" and lab.rows()[0].exit_reason == "손절"
    assert len(a) == 2 and a[1][0] >= T0 + 722 * F.M15
    lab.r[K.BAR_KEY] = json.dumps({"last": T0 + 719 * F.M15})                                         # 자리 기록이 뒤로 가도
    lab.at(724)
    assert [(x.entry_ts, x.status) for x in lab.rows()] == a


def test_worker_off_quiet_failures_and_delisting(lab, monkeypatch):
    lab.mode = "off"
    assert lab.at(720)["skipped"] == "off" and not lab.calls
    lab.mode = "on"                                                                   # on 이어도 가상
    monkeypatch.setattr(K, "QUIET_H", 24)
    assert lab.at(720)["skipped"] == "quiet"
    monkeypatch.setattr(K, "QUIET_H", 0)
    lab.fail = {"1d"}
    assert lab.at(720)["failed"] == ["일봉 1종목"] and json.loads(lab.r[K.BAR_KEY])["sym"] == {"AUSDT": T0 + 718 * F.M15}
    lab.fail = {"15m"}
    assert lab.at(720)["failed"] == ["AUSDT"] and not lab.rows()
    lab.fail = set()
    lab.more((3.3, 3.31, 3.29, 3.3)); lab.at(720)
    assert len(lab.rows()) == 1
    lab.status, lab.fail = "SETTLING", {"15m"}
    assert lab.at(724)["failed"] == [] and lab.rows()[0].status == "OPEN"             # 조회 오류는 잠깐일 수 있다
    lab.fail = set()
    assert lab.at(730)["closed"] == 0                                                 # 목록에서 잠깐 빠진 것일 수 있다
    lab.at(720 + 97)                                                                  # 하루 동안 봉이 더 오지 않는다
    x = lab.rows()[0]
    assert len(lab.rows()) == 1 and x.status == "CLOSED" and x.exit_reason == "거래종료" and float(x.exit_price) == 3.3


def test_delisted_without_any_bars_closes_after_a_day(lab):
    lab.more((3.3, 3.31, 3.29, 3.3)); lab.at(720)
    lab.status, lab.fail = "SETTLING", {"15m"}
    assert lab.at(720 + 192 + 95)["closed"] == 0 and lab.at(720 + 192 + 97)["closed"] == 1
    x = lab.rows()[0]
    assert x.exit_reason == "확인불가" and x.roi_pct is None                            # 모르는 결과를 본전으로 적지 않는다


def test_downtime_is_reported_and_one_bad_symbol_does_not_repeat_it(lab):
    lab.r[K.BAR_KEY] = json.dumps({"last": T0 + 690 * F.M15})
    s = lab.at(720)
    assert s["lost_bars"] == 719 - 12 - 690 and "못했습니다" in lab.sent[-1]["body"]
    assert lab.at(721)["lost_bars"] == 0


def test_comparison_tiers_are_recorded_silently(lab, monkeypatch):
    import dataclasses
    wide = ((-1e9, 1e9),) * 5
    main = dataclasses.replace(F.TIERS[F.MODE], box=((1e8, 1e9),) * 5)
    monkeypatch.setattr(F, "TIERS", {F.MODE: main, "srg_up1": F.Tier("x", -1, "up", 2.0, 4.0, wide, 0.05, 0.10)})
    lab.more((3.3, 3.31, 3.29, 3.3))
    assert lab.at(720)["opened"] == 0                                                 # 4시간봉 기간 밖
    monkeypatch.setattr(F, "hot_spans", lambda b: [(0, 1 << 60)])
    lab.r.clear()
    assert lab.at(720)["opened"] == 1 and lab.sent == []
    x = lab.rows()[0]
    assert (x.mode, x.side, float(x.sl_price), float(x.tp_price)) == ("srg_up1", "SHORT", pytest.approx(3.465), pytest.approx(2.97))
    lab.more((3.3, 3.5, 3.3, 3.4)); lab.at(722)
    x = lab.rows()[0]
    assert x.exit_reason == "손절" and float(x.roi_pct) == pytest.approx(-5.2, abs=1e-3)


def test_hole_is_revisited_when_the_bar_arrives(lab):
    late = lab.bars.pop(717)
    lab.more((3.3, 3.31, 3.29, 3.3))
    for i, b in enumerate(lab.bars[717:]): b["t"] = T0 + (718 + i) * F.M15
    lab.r[K.BAR_KEY] = json.dumps({"last": T0 + 716 * F.M15})
    s = lab.at(720)
    seat = lambda: json.loads(lab.r[K.BAR_KEY])["sym"]
    assert s["opened"] == 0 and s["failed"] == [] and seat() == {"AUSDT": T0 + 716 * F.M15}
    lab.bars.insert(717, late)
    assert lab.at(720)["opened"] == 1 and json.loads(lab.r[K.BAR_KEY])["sym"] == {}


def _seat(lab): return json.loads(lab.r[K.BAR_KEY])["sym"]


def test_old_hole_late_open_and_empty_4h_keep_the_seat(lab):
    lab.more((3.3, 3.31, 3.29, 3.3))
    old = lab.bars.pop(300)                                                           # 701봉 안쪽의 옛 봉
    assert lab.at(720)["opened"] == 0 and _seat(lab) == {"AUSDT": T0 + 718 * F.M15}
    lab.bars.insert(300, old)
    now = lab.bars.pop()                                                              # 진입 봉 시가가 아직 없다
    assert lab.at(720)["dropped"] == 1 and _seat(lab) == {"AUSDT": T0 + 718 * F.M15}
    lab.bars.append(now)
    lab.qv4 = None                                                                    # 비교 칸 자료가 비면 자리를 남긴다(본 칸은 기록)
    assert lab.at(720)["opened"] == 1 and _seat(lab) == {"AUSDT": T0 + 718 * F.M15}
    lab.qv4 = "1"
    assert lab.at(720)["opened"] == 0 and _seat(lab) == {} and len(lab.rows()) == 1


def test_gap_in_an_open_trade_keeps_the_later_signal(lab):
    lab.more((3.3, 3.31, 3.29, 3.3)); lab.at(720)
    lab.more((3.3, 3.31, 2.8, 2.9), (3.3, 3.3, 3.3, 3.3), (3.3, 3.3, 3.3, 3.3), (3.3, 3.3, 3.3, 3.3))
    lost = lab.bars.pop(721)
    s = lab.at(724)
    assert s["gap"] == ["AUSDT"] and len(lab.rows()) == 1 and _seat(lab) == {"AUSDT": T0 + 719 * F.M15}
    lab.bars.insert(721, lost)
    lab.at(724)
    assert [x.status for x in lab.rows()] == ["CLOSED", "OPEN"] and lab.rows()[0].exit_reason == "손절" and _seat(lab) == {}


def test_4h_failure_does_not_block_the_main_tier(lab):
    lab.more((3.3, 3.31, 3.29, 3.3))
    lab.fail = {"4h"}
    s = lab.at(720)
    assert s["opened"] == 1 and s["failed"] == [] and _seat(lab) == {"AUSDT": T0 + 718 * F.M15}


def test_short_reply_of_an_old_coin_is_a_hole():
    b = rally()
    end = b[-1]["t"]
    assert not F.has_hole(b[30:], end - 700 * F.M15, end) and F.has_hole(b[30:], end - 700 * F.M15, end, born=T0)
    assert not F.has_hole(b[30:], end - 700 * F.M15, end, born=T0 + 30 * F.M15 - 5) and F.has_hole([], 0, end)


def test_redis_read_error_does_not_reset_the_seat(lab, monkeypatch):
    lab.r[K.BAR_KEY] = "{broken"
    assert lab.at(720)["skipped"].startswith("seat:") and lab.r[K.BAR_KEY] == "{broken" and not lab.calls


def test_broken_volume_keeps_the_prices():
    b, _ = K.to_bars([[T0, "1", "2", "0.5", "1.5", "9", 0, None]], T0 + F.M15)
    assert len(b) == 1 and F.ok_price(b[0]) and not F.ok_bar(b[0])


def test_indicators_match_a_plain_second_calculation():
    b = rally()
    c, got = [x["c"] for x in b], F.indicators(b)
    e = lambda x, n: [y := x[0]] + [y := y + 2 / (n + 1) * (v - y) for v in x[1:]]
    u = d = 0.0
    for a, z in zip(c, c[1:]):
        u, d = (u * 5 + max(z - a, 0)) / 6, (d * 5 + max(a - z, 0)) / 6
    dif = [p - q for p, q in zip(e(c, 12), e(c, 26))]
    assert got["rsi"][-1] == pytest.approx(100 * u / (u + d)) and got["dif"][-1] == pytest.approx(100 * dif[-1] / c[-1])
    assert got["hist"][-1] == pytest.approx(100 * (dif[-1] - e(dif, 9)[-1]) / c[-1])
    import statistics as st
    pb, cci = F.band_cci(b, len(b) - 1)
    tp = [(x["h"] + x["l"] + x["c"]) / 3 for x in b[-9:]]
    assert pb == pytest.approx(50 + 25 * (c[-1] - st.fmean(c[-20:])) / st.pstdev(c[-20:]))
    assert cci == pytest.approx((tp[-1] - st.fmean(tp)) / 0.015 / st.fmean(abs(x - st.fmean(tp)) for x in tp))


def test_missing_last_bar_waits(lab):
    s = lab.at(725)                                                                   # 720~724 봉이 아직 안 옴
    assert s["failed"] == ["AUSDT"] and not lab.rows()


def test_no_order_code_and_wiring():
    for f in ("services/surge_follow.py", "workers/surge_follow_worker.py"):
        src = (APP / f).read_text(encoding="utf-8")
        for bad in ("place_order", "new_order", "create_order", "execution_service", "create_strategy_instance", "StrategyInstance", "decrypt"):
            assert bad not in src, (f, bad)
    from app.api.v1.strategy_activity import NOTE_KEYS, SHADOW_MODES
    from app.integrations.binance.weight_priority import is_low_priority
    assert is_low_priority("surge_follow") and F.MODE in SHADOW_MODES and F.MODE in NOTE_KEYS and len(F.MODE) <= 8
    assert 'id="surge_follow"' in (APP / "workers/scheduler_runner.py").read_text(encoding="utf-8")
