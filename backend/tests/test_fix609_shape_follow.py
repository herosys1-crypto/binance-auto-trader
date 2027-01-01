"""Fix 609 차트 모양 2개 LONG 가상매매 — 규칙 경계 · 워커(가짜 거래소) · 주문 없음."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models.pump_flip_trade import PumpFlipTrade as Row
from app.services import shape_follow as F
from app.workers import shape_follow_worker as K

APP = Path(__file__).resolve().parents[1] / "app"
H = F.H1
T0 = 1_800_000_000_000 // K.D1 * K.D1 - 60 * K.D1
OLD = T0 - 90 * K.D1


def bar(k, o, h, lo, c, qv=1e6):
    return {"t": T0 + k * H, "o": o, "h": h, "l": lo, "c": c, "qv": qv}


def triangle(n=800, top=4.0, last=4.05):
    """평평 1 → 저항선 top, 지지선이 올라오는 1시간봉 50개 → 마지막 봉이 저항선을 넘는다. 신호 봉 = n-1."""
    y = [top if k // 5 % 2 else 3.5 + .006 * k for k in range(50)] + [last]
    b = [bar(k, 1, 1, 1, 1) for k in range(n - 51)]
    return b + [bar(n - 51 + k, c, c, c, c) for k, c in enumerate(y)]


def bounce(n=800):
    """3.0~4.0 상자를 오가는 4시간봉 50개 → 마지막 4시간봉이 지지선까지 갔다가 양봉. 신호 봉 = n-1 (n 은 4의 배수)."""
    y = [4.0 if k // 5 % 2 else 3.0 for k in range(50)]
    b = [bar(k, 1, 1, 1, 1) for k in range(n - 204)]
    for k, c in enumerate(y):
        b += [bar(n - 204 + 4 * k + j, c, c, c, c) for j in range(4)]
    return b + [bar(n - 4, 3.05, 3.05, 3.02, 3.02), bar(n - 3, 3.02, 3.1, 3.02, 3.1), bar(n - 2, 3.1, 3.1, 3.1, 3.1), bar(n - 1, 3.1, 3.2, 3.1, 3.2)]


def go(b, since=0, last=None, opens=None, listed=OLD, upto=None):
    op = {x["t"]: x["o"] for x in b} | {b[-1]["t"] + H: b[-1]["c"]} if opens is None else opens
    return F.walk(b, last or {}, T0 + since * H, b[-1]["t"] if upto is None else upto, op, listed)


def opened(w): return [(e["mode"], (e["entry_t"] - T0) // H) for e in w["events"] if e["kind"] == "open"]


def test_signals_and_boundaries():
    assert opened(go(triangle(), 799)) == [("cs_tri", 800)] and opened(go(triangle(last=3.99), 799)) == []
    assert opened(go(bounce(), 799)) == [("cs_sup", 800)]
    assert opened(go(bounce()[:-1], 798)) == []                                                           # 4시간봉이 끝나기 전에는 보지 않는다
    low = [{**x, **{k: x[k] * (1.36 if x["h"] == 1 else 1) for k in "ohlc"}} for x in triangle()]
    assert opened(go(low, 799)) == []                                                                     # 4.05 / 1.36 < 3
    assert opened(go([{**x, "qv": 4.1e5} for x in triangle()], 799)) == [] and opened(go([{**x, "qv": 4.2e5} for x in triangle()], 799)) != []
    end = T0 + 800 * H
    assert opened(go(triangle(), 799, listed=end - F.LISTED)) != [] and opened(go(triangle(), 799, listed=end - F.LISTED + 1)) == []
    assert opened(go(triangle(n=720), 719)) == [("cs_tri", 720)] and opened(go(triangle(n=719), 718)) == []
    b = triangle(); del b[100]
    assert opened(go(b, 799)) == []                                                                       # 30일이 이어져 있지 않으면 판정하지 않는다


def test_hold_exit_and_no_overlap():
    b = triangle() + [bar(800 + k, 4.05, 4.1, 4.0, 4.05) for k in range(23)]
    assert [e["kind"] for e in go(b, 799)["events"]] == ["open"]
    b.append(bar(823, 4.05, 9, .1, 5.0))
    ev = go(b, 799)["events"]
    assert (ev[1]["price"], ev[1]["end"], ev[1]["why"]) == (5.0, T0 + 824 * H, "기한")                    # 중간 고저는 보지 않는다
    last = {"cs_tri": {"entry": 4.0, "entry_t": T0 + 777 * H, "end": None}}
    assert opened(go(triangle(), 799, last)) == []                                                        # 앞 거래의 보유가 끝나기 전
    last = {"cs_tri": {"entry": 4.0, "entry_t": T0 + 776 * H, "end": None}}
    assert [e["kind"] for e in go(triangle(), 799, last)["events"]] == ["close", "open"]
    assert opened(go(triangle(), 799, {"cs_tri": {"entry": 4.05, "entry_t": T0 + 800 * H, "end": None}})) == []      # 두 번 처리해도 한 번
    assert opened(go(triangle(), 799, {"cs_sup": {"entry": 4.0, "entry_t": T0 + 790 * H, "end": None}})) == [("cs_tri", 800)]   # 두 모양은 따로


def test_missing_exit_bar_is_a_gap_and_missing_open_waits():
    b = triangle() + [bar(800 + k, 4, 4, 4, 4) for k in range(30)]
    del b[823]
    w = go(b, 826, {"cs_tri": {"entry": 4.0, "entry_t": T0 + 800 * H, "end": None}})
    assert w["gap"] and w["events"] == []
    w = go(triangle(), 799, opens={})
    assert w["events"] == [] and w["dropped_at"] == T0 + 799 * H
    assert F.net_pct(4, 5, .001) == pytest.approx(25 - .2 - .1)


def test_the_two_shapes_do_not_block_each_other():
    """한 모양의 시가가 아직 없거나 청산 봉이 빠져도 다른 모양은 그대로 간다 · 거래대금만 깨진 봉으로는 닫을 수 있다 (교차 감사)."""
    sup = {"cs_sup": {"entry": 4.0, "entry_t": T0 + 728 * H, "end": None}}
    w = go(triangle(), 799, sup, opens={})
    assert [(e["kind"], e["mode"]) for e in w["events"]] == [("close", "cs_sup")] and w["dropped_at"] == T0 + 799 * H
    w = go(triangle(), 799, {"cs_sup": {"entry": 4.0, "entry_t": T0 + 700 * H, "end": None}}, upto=T0 + 799 * H)
    assert ("open", "cs_tri") in [(e["kind"], e["mode"]) for e in w["events"]]
    b = triangle() + [bar(800 + k, 4, 4, 4, 4) for k in range(24)]; b[823]["qv"] = float("nan")
    assert [e["kind"] for e in go(b, 823, {"cs_tri": {"entry": 4.0, "entry_t": T0 + 800 * H, "end": None}})["events"]] == ["close"]


def test_a_hole_after_the_signal_does_not_erase_it():
    """밀린 봉을 한꺼번에 볼 때 중간 봉이 비어도 그 앞의 신호는 남는다 (Gemini 심판)."""
    assert {m: g.hold for m, g in F.RULES.items()} == {"cs_sup": 72, "cs_tri": 24}
    b = triangle() + [bar(800, 4.05, 4.05, 4.05, 4.05), bar(802, 4, 4, 4, 4)]
    assert opened(go(b, 799)) == opened(go(b[:-1], 799)) == [("cs_tri", 800)]


def test_wrong_times_are_refused_loudly():
    up = T0 + 799 * H
    for since, upto, listed in ((float("nan"), up, OLD), (up, float("nan"), OLD), (up, float("inf"), OLD), (float(up), up, OLD), (up, up, float("-inf")), (up, up, None)):
        with pytest.raises(ValueError):
            F.walk(triangle(), {}, since, upto, {}, listed)
    with pytest.raises(ValueError):
        F.walk([{**triangle()[0], "t": None}], {}, up, up, {}, OLD)


def test_high_outside_seven_days_does_not_count():
    for k, want in ((631, []), (632, [("cs_tri", 800)])):                     # 신호 봉 799 의 168봉 창 = 632~799
        b = [{**x, **({z: 1.5 for z in "ohlc"} if x["h"] == 1 else {})} for x in triangle()]
        b[k] = bar(k, 1.5, 9, 1.5, 1.5)
        assert opened(go(b, 799)) == want


def test_exact_three_times_and_exact_volume():
    b = triangle(top=3.9, last=4.5)
    low = lambda v: [{**x, **({k: v for k in "ohlc"} if x["h"] == 1 else {})} for x in b]   # noqa: E731
    assert opened(go(low(1.5), 799)) == [("cs_tri", 800)] and opened(go(low(1.5000001), 799)) == []
    q = lambda v: [{**x, "qv": v} for x in triangle()]   # noqa: E731
    assert opened(go(q(F.MIN_QV / 24 * 1.0000001), 799)) != [] and opened(go(q(F.MIN_QV / 24 * .9999999), 799)) == []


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
    L = SimpleNamespace(db=sessionmaker(bind=eng), r=Redis(), bars=triangle(), now=0, fail=set(), fund=[], sent=[], calls=[], status="TRADING", mode="shadow", listed=OLD)

    class BC:
        def __init__(self, **k): assert k == {"api_key": "", "api_secret": "", "is_testnet": False}
        def get_exchange_info(self):
            return {"symbols": [{"symbol": s, "quoteAsset": "USDT", "contractType": "PERPETUAL", "status": st, "underlyingType": "COIN", "onboardDate": L.listed}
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

    def at(k): L.now = T0 + k * H + 360_000; return K.run_shape_follow_once()
    L.at, L.rows = at, lambda: L.db().query(Row).order_by(Row.id).all()
    L.more = lambda n, c=4.1: [L.bars.append(bar(len(L.bars), c, c, c, c)) for _ in range(n)]
    return L


def test_worker_opens_holds_and_closes(lab):
    lab.more(1)
    s = lab.at(800)
    x = lab.rows()[0]
    assert (s["opened"], s["held"], s["failed"], s["gap"]) == (1, 1, [], []) and (x.mode, x.side, x.status, float(x.entry_price), float(x.sl_price)) == ("cs_tri", "LONG", "OPEN", 4.1, 0)
    assert lab.at(800)["skipped"] == "done"
    lab.r.clear(); lab.more(24, 4.51); lab.fund = [{"fundingTime": T0 + 808 * H + 3, "fundingRate": "0.01"}]   # 레디스를 잃어도 DB 로 이어진다
    assert lab.at(823)["closed"] == 0 and lab.at(824)["closed"] == 1
    x = lab.rows()[0]
    assert x.exit_reason == "기한" and float(x.roi_pct) == pytest.approx(10 - .2 - 1)
    assert lab.sent and all("주문 없음" in m["title"] and "차트 모양 LONG" in m["title"] for m in lab.sent)


def test_worker_failure_keeps_the_seat(lab):
    lab.more(1); lab.fail = {"1h"}
    assert lab.at(800)["failed"] == ["AUSDT"] and not lab.rows()
    lab.fail = set(); lab.more(3)
    assert lab.at(803)["opened"] == 1 and lab.rows()[0].entry_ts == T0 + 800 * H                          # 늦어도 그 봉 시가
    lab.r[K.BAR_KEY] = json.dumps({"last": T0 + 798 * H}); lab.at(803)
    assert len(lab.rows()) == 1
    lab.more(30); lab.fail = {"fund"}
    assert lab.at(826)["failed"] == ["AUSDT"] and lab.rows()[0].status == "OPEN"


def test_a_hole_keeps_the_seat_until_it_is_filled(lab):
    lab.more(1); gone = lab.bars.pop(300)
    s = lab.at(800)
    assert (s["opened"], s["gap"]) == (0, ["AUSDT"]) and json.loads(lab.r[K.BAR_KEY])["sym"]["AUSDT"] == T0 + 798 * H
    lab.bars.insert(300, gone)
    assert lab.at(800)["opened"] == 1


def test_held_coin_without_daily_bars_does_not_stay_in_the_retry_list(lab):
    lab.more(1); lab.at(800); lab.more(1)
    lab.r = Redis({K.BAR_KEY: lab.r[K.BAR_KEY]}); lab.fail = {"1d"}            # 일봉 저장소를 잃고 일봉 조회도 실패
    s = lab.at(801)
    assert s["held"] == 1 and "AUSDT" not in json.loads(lab.r[K.BAR_KEY])["sym"]


def test_open_price_not_yet_available_waits(lab):
    assert lab.at(800)["opened"] == 0 and json.loads(lab.r[K.BAR_KEY])["sym"]["AUSDT"] == T0 + 798 * H
    lab.more(1)
    assert lab.at(800)["opened"] == 1


def test_delisted_hole_new_coin_and_off(lab):
    lab.more(1); lab.at(800); lab.status = "SETTLING"
    assert lab.at(824)["closed"] == 0 and lab.at(825)["closed"] == 1 and lab.rows()[0].exit_reason == "거래종료"
    lab.mode = "off"; n = len(lab.calls)
    assert lab.at(830)["skipped"] == "off" and len(lab.calls) == n
    b = {"cs_tri": {"id": 1, "entry": 4.0, "entry_t": T0, "end": None}}
    z = T0 + 23 * H
    assert K.forced(b, set(), [bar(5, 4, 5, 4, 4.4)], True, z + 23 * H) == [] and K.forced(b, set(), [bar(5, 4, 5, 4, 4.4)], True, z + 24 * H)[0]["price"] == 4.4
    assert K.forced(b, set(), [], True, z + 7 * 24 * H)[0]["why"] == "확인불가" and K.forced(b, set(), [], False, z + 7 * 24 * H - H) == [] and K.forced(b, {"cs_tri"}, [], True, z + 99 * H) == []


def test_one_failed_lookup_does_not_erase_a_delisted_loss(lab):
    """상장 폐지 종목의 조회가 잠깐 실패해도 기다렸다가 마지막 종가로 손실을 남긴다 (Gemini 심판)."""
    lab.more(1); lab.at(800); lab.more(5, 2.0); lab.status = "SETTLING"; lab.fail = {"1h"}
    s = lab.at(831)
    assert s["closed"] == 0 and s["failed"] == ["AUSDT"] and lab.rows()[0].status == "OPEN"
    lab.fail = set()
    assert lab.at(832)["closed"] == 1
    x = lab.rows()[0]
    assert x.exit_reason == "거래종료" and float(x.roi_pct) == pytest.approx((2 / 4.1 - 1) * 100 - .2, abs=1e-3)


def test_delisted_loss_is_recorded_even_if_funding_never_comes(lab):
    """폐지 종목의 펀딩비만 계속 안 나오면 7일 기다린 뒤 펀딩 없이 손실을 남긴다 (Codex 검토). 거래 중인 종목은 계속 기다린다."""
    lab.more(1); lab.at(800); lab.more(5, 2.0); lab.status = "SETTLING"; lab.fail = {"fund"}
    assert lab.at(823 + 168)["failed"] == ["AUSDT"] and lab.rows()[0].status == "OPEN"
    assert lab.at(824 + 168)["closed"] == 1 and float(lab.rows()[0].roi_pct) == pytest.approx((2 / 4.1 - 1) * 100 - .2, abs=1e-3)
    assert "펀딩비 제외" in lab.sent[-1]["body"]


def test_delisted_coin_that_can_never_be_read_is_left_out_after_a_week(lab):
    lab.more(1); lab.at(800); lab.status = "SETTLING"; lab.fail = {"1h"}
    assert lab.at(823 + 168)["closed"] == 0 and lab.at(824 + 168)["closed"] == 1
    assert lab.rows()[0].exit_reason == "확인불가" and lab.rows()[0].roi_pct is None


def test_coin_listed_less_than_60_days_is_skipped(lab):
    lab.more(1); lab.listed = T0 + 800 * H - F.LISTED + 1
    assert lab.at(800)["opened"] == 0


def test_no_order_code_and_wiring():
    for f in ("services/shape_follow.py", "services/chart_shapes.py", "workers/shape_follow_worker.py"):
        src = (APP / f).read_text(encoding="utf-8")
        for bad in ("place_order", "new_order", "create_order", "execution_service", "create_strategy_instance", "StrategyInstance", "decrypt"):
            assert bad not in src, (f, bad)
    from app.api.v1.strategy_activity import NOTE_KEYS, SHADOW_MODES
    from app.integrations.binance.weight_priority import is_low_priority
    assert is_low_priority("shape_follow") and all(m in SHADOW_MODES and m in NOTE_KEYS and len(m) <= 8 for m in F.RULES)
    assert 'id="shape_follow"' in (APP / "workers/scheduler_runner.py").read_text(encoding="utf-8")
