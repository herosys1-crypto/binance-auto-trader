"""Fix 607 급등 SHORT → LONG 뒤집기 가상매매 — 규칙 경계 · 워커(가짜 거래소) · 주문 없음."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models.pump_flip_trade import PumpFlipTrade as Row
from app.services import tier_flip as F
from app.workers import tier_flip_worker as K

APP = Path(__file__).resolve().parents[1] / "app"
T0 = 1_800_000_000_000 // K.D1 * K.D1 - 60 * K.D1
H = F.H1


def bar(k, o, h, l, c, qv=1e6):
    return {"t": T0 + k * H, "o": o, "h": h, "l": l, "c": c, "qv": qv}


def pump(top=3.2, n=800):
    """평평하다가 마지막 두 봉에서 top 까지 오르고 꺾인다. 신호 봉 = n-1."""
    b = [bar(k, 1, 1, 1, 1) for k in range(n - 2)]
    return b + [bar(n - 2, 1, top, 1, top - .05), bar(n - 1, top - .05, top - .05, top - .3, top - .2)]


def go(bars, since=0, legs=(), upto=None, opens=None, young=False):
    return F.walk(bars, list(legs), T0 + since * H, bars[-1]["t"] if upto is None else upto, opens if opens is not None else {b["t"]: b["o"] for b in bars} | {bars[-1]["t"] + H: bars[-1]["c"]}, young)


def opened(w): return [(e["mode"], (e["entry_t"] - T0) // H) for e in w["events"] if e["kind"] == "open"]


def test_signal_boundaries():
    assert opened(go(pump())) == [("tf_s1", 800)]
    assert opened(go(pump(3.0))) == [("tf_s1", 800)] and opened(go(pump(2.99))) == []
    b = pump(); b[-1] = bar(799, 3.15, 3.15, 3.1, 3.16); b[-1]["h"] = 3.16
    assert opened(go(b)) == []                                                    # 음봉이 아니면 꺾임이 아니다
    b = [{**x, "qv": 4.1e5} for x in pump()]
    assert opened(go(b)) == [] and opened(go([{**x, "qv": 4.2e5} for x in pump()])) == [("tf_s1", 800)]
    assert opened(go(pump(n=700))) == [] and opened(go(pump(n=700), young=True)) == [("tf_s1", 700)]       # 30일이 안 되면 상장 첫 봉일 때만
    assert opened(go(pump(n=336), young=True)) == [] and opened(go(pump(n=337), young=True)) == [("tf_s1", 337)]



def test_young_coin_with_a_hole_waits_for_30_days():
    b = pump(n=700); del b[100]
    assert opened(go(b, young=True)) == [] and F.short_history(b, T0 + 650 * H, b[-1]["t"], True)
    b = pump(n=900); del b[100]
    assert opened(go(b, since=890, young=True)) == [("tf_s1", 900)]



def rep(mode, bars, upto=None): return F.replay(mode, 10.0, T0, bars, bars[-1]["t"] if upto is None else upto)


def test_exits_short_and_long():
    r = rep("tf_s1", [bar(0, 10, 11.5, 7, 9)])
    assert (r["why"], r["price"], r["end"]) == ("손절", pytest.approx(11.5), T0 + H)                      # 진입 봉도 손절은 본다 · 같은 봉이면 손절
    assert not rep("tf_s1", [bar(0, 10, 10, 7, 9)])["closed"]                                             # 진입 봉의 익절은 보지 않는다
    r = rep("tf_s1", [bar(0, 10, 10, 9, 9), bar(1, 7, 7.5, 6, 7)])
    assert (r["why"], r["price"]) == ("익절", pytest.approx(8))                                            # 유리하게 열려도 익절선
    assert rep("tf_s1", [bar(0, 10, 10, 10, 10), bar(1, 13, 13, 12, 12)])["price"] == 13                   # 넘어 열리면 불리한 시가
    r = rep("tf_l1", [bar(0, 10, 25, 9, 10), bar(1, 7, 7.2, 6, 7)])
    assert (r["why"], r["price"]) == ("손절", 7)
    assert rep("tf_l1", [bar(0, 10, 10, 10, 10), bar(1, 10, 20, 9, 19)])["price"] == 20
    for m, n in (("tf_s1", 168), ("tf_l1", 169)):
        flat = [bar(k, 10, 10, 10, 10) for k in range(200)]
        assert rep(m, flat)["end"] == T0 + n * H and rep(m, flat)["why"] == "기한" and not rep(m, flat[:n - 1])["closed"]
    assert rep("tf_s1", [bar(0, 10, 10, 10, 10), bar(2, 10, 20, 1, 10)])["gap"]


def test_net_pct_signs():
    assert F.net_pct("tf_s1", 10, 8, 0.01) == pytest.approx(20 - 0.2 + 1) and F.net_pct("tf_l1", 10, 20, 0.01) == pytest.approx(100 - 0.2 - 1)


def up_to(bars, target, step=1.12):
    """손절을 거쳐 target 까지 오르고 마지막 봉에서 꺾인다."""
    p, k = bars[-1]["c"], len(bars)
    while p < target:
        c = min(p * step, target); bars.append(bar(k, p, c, p, c)); p, k = c, k + 1
    bars.append(bar(k, p, p, p * .95, p * .96))
    return bars


def test_flip_then_next_tiers():
    b = up_to(up_to(pump(), 11.0), 21.0)
    ev = go(b)["events"]
    got = [(e["mode"], e["kind"], e.get("why")) for e in ev]
    assert got[:4] == [("tf_s1", "open", None), ("tf_s1", "close", "손절"), ("tf_l1", "open", None), ("tf_l1", "close", "익절")]
    assert ev[2]["entry_t"] == ev[1]["end"]
    assert [m for m, k, _ in got if k == "open"] == ["tf_s1", "tf_l1", "tf_s2", "tf_s3"]


def test_no_flip_after_profit_and_cycle_restart():
    b = pump()
    b += [bar(800, 3, 3, 2.9, 2.9), bar(801, 2.9, 2.9, 2.0, 2.0)]
    b += [bar(k, 2, 2, 2, 2) for k in range(802, 1700)]
    w = go(b)
    assert opened(w) == [("tf_s1", 800)] and w["events"][-1]["why"] == "익절"
    assert opened(go(up_to(list(b[:900]), 4.0)))[1:] == []                                                 # 같은 순환에서 10배가 아니면 다시 안 들어감
    z = up_to(b, 6.5, 1.5)
    assert [m for m, _ in opened(go(z))] == ["tf_s1", "tf_s1"]                                              # 고점 뒤 30일이 지나면 새 순환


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
    L = SimpleNamespace(db=sessionmaker(bind=eng), r=Redis(), bars=pump(), now=0, fail=set(), fund=[], sent=[], calls=[], status="TRADING", mode="shadow")

    class BC:
        def __init__(self, **k): assert k == {"api_key": "", "api_secret": "", "is_testnet": False}
        def get_exchange_info(self): return {"symbols": [{"symbol": s, "quoteAsset": "USDT", "contractType": "PERPETUAL", "status": st, "underlyingType": "COIN"} for s, st in (("AUSDT", L.status), ("BUSDT", "TRADING"))]}
        def get_24hr_ticker(self): return [{"symbol": "AUSDT", "highPrice": "3.2", "lowPrice": "1", "quoteVolume": "5e7"}]
        def get_klines(self, *, symbol, interval, limit=0, start_time=None):
            L.calls.append((interval, limit, start_time))
            if interval in L.fail: raise RuntimeError("x")
            if interval == "1d": return [[0, 1, 1, 1, 1]]
            v = [[b["t"], b["o"], b["h"], b["l"], b["c"], 0, 0, b["qv"]] for b in L.bars if b["t"] <= L.now and (start_time is None or b["t"] >= start_time)]
            return v[-limit:] if start_time is None else v[:limit]
        def get_funding_rates(self, **k):
            if "fund" in L.fail: raise RuntimeError("x")
            return L.fund
    import app.integrations.binance.client as C
    import app.services.notification_service as NS
    monkeypatch.setattr(C, "BinanceClient", BC); monkeypatch.setattr(C, "get_ip_ban_remaining_sec", lambda: 0)
    monkeypatch.setattr(NS, "NotificationService", lambda db: SimpleNamespace(send_system_alert=lambda **k: L.sent.append(k)))
    monkeypatch.setattr(K, "SessionLocal", L.db); monkeypatch.setattr(K, "get_redis_client", lambda: L.r); monkeypatch.setattr(K.W, "_now_ms", lambda: L.now)
    monkeypatch.setattr(K.W, "_setting", lambda db, k, d: {K.S_MODE: L.mode}.get(k, d)); monkeypatch.setattr(K, "QUIET_H", 0)

    def at(k): L.now = T0 + k * H + 240_000; return K.run_tier_flip_once()
    L.at, L.rows = at, lambda: L.db().query(Row).order_by(Row.id).all()
    L.more = lambda *p: [L.bars.append(bar(len(L.bars), *x)) for x in p]
    L.view = lambda: [(x.mode, x.side, x.status, x.exit_reason, (x.entry_ts - T0) // H) for x in L.rows()]
    return L


def test_worker_short_stop_flip_and_restart(lab):
    lab.more((3.0, 3.01, 2.99, 3.0))
    s = lab.at(800)
    assert (s["opened"], s["held"], s["failed"], s["gap"]) == (1, 1, [], []) and lab.view() == [("tf_s1", "SHORT", "OPEN", None, 800)]
    x = lab.rows()[0]
    assert float(x.entry_price) == 3.0 and float(x.sl_price) == pytest.approx(3.45) and float(x.tp_price) == pytest.approx(2.4)
    assert lab.at(800)["skipped"] == "done"
    lab.more((3.0, 3.6, 3.0, 3.5), (3.5, 3.55, 3.5, 3.5))
    s = lab.at(802)
    assert (s["closed"], s["opened"]) == (1, 1)
    assert lab.view() == [("tf_s1", "SHORT", "CLOSED", "손절", 800), ("tf_l1", "LONG", "OPEN", None, 802)]
    assert float(lab.rows()[0].roi_pct) == pytest.approx(-15.2) and float(lab.rows()[1].tp_price) == pytest.approx(7.0)
    lab.r.clear()                                                                                         # 레디스를 잃어도 순환은 DB 로 이어진다
    lab.more((3.5, 7.1, 3.5, 7.0), (7.0, 7.0, 7.0, 7.0))
    lab.fund = [{"fundingTime": T0 + 803 * H + 3, "fundingRate": "0.002"}]
    s = lab.at(804)
    assert s["closed"] == 1 and lab.view()[1][3] == "익절" and float(lab.rows()[1].roi_pct) == pytest.approx(100 - .2 - .2)
    assert lab.sent and all("주문 없음" in m["title"] and "LONG 뒤집기" in m["title"] for m in lab.sent)


def test_flip_waits_for_open_price_even_after_long_stop(lab):
    lab.more((3.0, 3.01, 2.99, 3.0)); lab.at(800)
    lab.more((3.0, 3.6, 3.0, 3.5))
    s = lab.at(802)                                                                                       # 802 봉 시가가 아직 안 옴
    assert (s["closed"], s["opened"]) == (1, 0) and json.loads(lab.r[K.BAR_KEY])["sym"]["AUSDT"] == T0 + 800 * H
    lab.more(*[(3.5, 3.6, 3.4, 3.5)] * 40)
    lab.at(840)                                                                                           # 12시간 넘게 늦어도 뒤집기는 그 봉 시가로 연다
    assert lab.view()[1] == ("tf_l1", "LONG", "OPEN", None, 802) and float(lab.rows()[1].entry_price) == 3.5


def test_failures_keep_the_seat(lab):
    lab.more((3.0, 3.01, 2.99, 3.0)); lab.fail = {"1h"}
    assert lab.at(800)["failed"] == ["AUSDT"] and not lab.rows()
    lab.fail = set(); lab.more((3.0, 3.05, 2.9, 3.0), (3.0, 3.6, 3.0, 3.5), (3.5, 3.5, 3.5, 3.5))
    lab.fail = {"fund"}
    assert lab.at(803)["failed"] == ["AUSDT"] and not lab.rows()                                         # 펀딩을 모르면 통째로 되돌린다
    lab.fail = set()
    lab.at(803)
    assert [v[0] for v in lab.view()] == ["tf_s1", "tf_l1"] and lab.view()[0][4] == 800
    lab.r[K.BAR_KEY] = json.dumps({"last": T0 + 798 * H}); lab.at(803)
    assert len(lab.rows()) == 2                                                                           # 자리 기록이 뒤로 가도 겹치지 않는다


def test_delisted_and_off(lab):
    lab.more((3.0, 3.01, 2.99, 3.0)); lab.at(800); lab.status = "SETTLING"
    assert lab.at(810)["closed"] == 0
    assert lab.at(830)["closed"] == 1 and lab.rows()[0].exit_reason == "거래종료" and float(lab.rows()[0].roi_pct) == pytest.approx(-.2)
    lab.mode = "off"; n = len(lab.calls)
    assert lab.at(831)["skipped"] == "off" and len(lab.calls) == n


def test_young_coin_and_old_cycle_paging(lab):
    lab.bars = pump(n=400); lab.more((3.0, 3.01, 2.99, 3.0)); lab.at(400)
    assert lab.view() == [("tf_s1", "SHORT", "OPEN", None, 400)]
    lab.more((3.0, 3.0, 2.0, 2.0), *[(2, 2, 2, 2)] * 2600)
    lab.at(402); assert lab.view()[0][3] == "익절"
    lab.calls.clear(); s = lab.at(2900)
    assert s["failed"] == [] and s["gap"] == [] and len([c for c in lab.calls if c[0] == "1h"]) == 2      # 옛 순환 시작까지 두 쪽


def test_candidates():
    t = lambda s, h, l, q="1e7": {"symbol": s, "highPrice": h, "lowPrice": l, "quoteVolume": q}
    d = {"A": {"lo": 1, "hi": 1}, "B": {"lo": 1, "hi": 3}, "C": {"lo": 1, "hi": 1}, "E": {"lo": 1, "hi": 9}}
    got = K.candidates([t("A", "2.99", "2"), t("B", "1", "1"), t("C", "3", "2"), t("D", "1", "1"), t("E", "9", "1", "1e6"), t("Z", "9", "1")], {"A", "B", "C", "D", "E"}, d)
    assert got == (["B", "C"], ["D"])


def test_no_order_code_and_wiring():
    for f in ("services/tier_flip.py", "workers/tier_flip_worker.py"):
        src = (APP / f).read_text(encoding="utf-8")
        for bad in ("place_order", "new_order", "create_order", "execution_service", "create_strategy_instance", "StrategyInstance", "decrypt"):
            assert bad not in src, (f, bad)
    from app.api.v1.strategy_activity import NOTE_KEYS, SHADOW_MODES
    from app.integrations.binance.weight_priority import is_low_priority
    assert is_low_priority("tier_flip") and all(m in SHADOW_MODES and m in NOTE_KEYS and len(m) <= 8 for m in F.LEGS)
    assert 'id="tier_flip"' in (APP / "workers/scheduler_runner.py").read_text(encoding="utf-8")
