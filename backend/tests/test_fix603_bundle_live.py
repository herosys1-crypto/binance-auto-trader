"""Fix 603 — 분산 묶음 실주문 워커. 거래소는 가짜, DB 는 sqlite."""
import copy
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace as NS

import pytest
from sqlalchemy import BigInteger, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles

pytest.importorskip("numpy")

from app.integrations.binance.client import BinanceAPIError
from app.models.bundle_live import BundleDay, BundleOrder as O, BundleRun
from app.models.exchange_account import ExchangeAccount
from app.models.system_setting import SystemSetting
from app.services import bundle_live as V
from app.workers import bundle_live_worker as W

DAY0 = 20_800
T0 = DAY0 * W.DAY
REAL_SAY = W._say
PX = {"AUSDT": 10.0, "BUSDT": 2.0, "CUSDT": 100.0, "BTCUSDT": 50_000.0}
ON = {V.S_MODE: "on", V.S_ACC: "2", V.S_CAP: "1000", V.S_LOSS: "100"}


@compiles(BigInteger, "sqlite")
def _bi(*a, **k):
    return "INTEGER"


@compiles(JSONB, "sqlite")
def _js(*a, **k):
    return "JSON"


def info():
    f = lambda st: [{"filterType": "LOT_SIZE", "stepSize": st, "minQty": st, "maxQty": "1000000"}, {"filterType": "MARKET_LOT_SIZE", "stepSize": st, "minQty": st, "maxQty": "100000"},
                    {"filterType": "MIN_NOTIONAL", "notional": "5"}]
    return {"symbols": [{"symbol": s, "status": "TRADING", "quoteAsset": "USDT", "contractType": "PERPETUAL", "underlyingType": "COIN", "underlyingSubType": [], "filters": f("0.001" if s == "BTCUSDT" else "0.1")} for s in PX]}


class Ex:
    """양방향 모드 가짜 거래소."""
    def __init__(self):
        self.pos, self.orders, self.sent, self.px, self.wallet, self.inc, self.fail, self.lev, self.now = {}, {}, [], dict(PX), D("1000"), [], {}, {}, T0

    def upnl(self):
        return sum(((D(str(self.px[s])) - e) * q * (1 if d == "LONG" else -1) for (s, d), (q, e) in self.pos.items()), D(0))

    def get_exchange_info(self): return info()
    def get_ticker_prices(self): return [{"symbol": s, "price": str(p)} for s, p in self.px.items()]
    def get_account(self): return {"totalMarginBalance": str(self.wallet + self.upnl())}
    def change_margin_type(self, **k): raise BinanceAPIError("same", status_code=400, code=-4046)
    def change_leverage(self, *, symbol, leverage): self.lev[symbol] = leverage

    def get_position_risk(self):
        return [{"symbol": s, "positionSide": d, "positionAmt": str(q if d == "LONG" else -q), "markPrice": str(self.px[s]),
                 "unRealizedProfit": str((D(str(self.px[s])) - e) * q * (1 if d == "LONG" else -1))} for (s, d), (q, e) in self.pos.items() if q]

    def get_income(self, *, start_time, end_time, limit): return [x for x in self.inc if start_time <= x["time"] <= end_time][:limit]

    def place_order(self, p):
        how = self.fail.pop(p["symbol"], None)
        if how in ("reject", "ban"):
            raise BinanceAPIError(how, status_code=400 if how == "reject" else 418, code=-2019 if how == "reject" else -1003, locally_suppressed=how == "ban")
        self.sent.append(p)
        if how == "lost":
            raise BinanceAPIError("network error")
        k, q, px = (p["symbol"], p["positionSide"]), D(p["quantity"]), D(str(self.px[p["symbol"]]))
        have, e = self.pos.get(k, (D(0), px))
        if (p["side"] == "BUY") == (k[1] == "LONG"):
            self.pos[k] = (have + q, (have * e + q * px) / (have + q))
        else:
            assert q <= have, "가진 것보다 많이 닫음"
            pnl = (px - e) * q * (1 if k[1] == "LONG" else -1)
            self.wallet += pnl
            self.inc.append({"time": self.now, "incomeType": "REALIZED_PNL", "income": str(pnl), "asset": "USDT", "symbol": k[0], "tranId": len(self.inc)})
            self.pos[k] = (have - q, e)
            if have == q:
                del self.pos[k]
        r = {"status": "FILLED", "executedQty": str(q), "avgPrice": str(px)}
        self.orders[p["newClientOrderId"]] = r
        if how == "new":
            return {"status": "NEW", "executedQty": "0"}
        if how == "timeout":
            raise BinanceAPIError("network error")
        return r

    def get_order(self, *, symbol, orig_client_order_id):
        if orig_client_order_id not in self.orders:
            raise BinanceAPIError("no", status_code=400, code=-2013)
        return self.orders[orig_client_order_id]


@pytest.fixture
def e(db_session, monkeypatch):
    db, ex = db_session, Ex()
    for i, c in ((1, False), (2, False)):
        db.add(ExchangeAccount(id=i, user_id=1, exchange_name="binance", api_key_enc="x", api_secret_enc="x", hedge_mode_enabled=True, is_testnet=False, is_active=True, copy_enabled=c))
    db.commit()
    kv = {}

    class R:
        def set(s, k, v, nx=False, ex=None):
            if nx and k in kv:
                return False
            kv[k] = v
            return True
        def get(s, k): return kv.get(k)

    env = NS(db=db, ex=ex, w={"AUSDT": 0.3, "BUSDT": -0.2}, said=[], kv=kv, computed=0, now=T0 + W.START_MS)
    monkeypatch.setattr(W, "_now", lambda: env.now)
    monkeypatch.setattr(W, "_redis", lambda: R())
    monkeypatch.setattr(W, "_client", lambda acc: ex)
    monkeypatch.setattr(W, "_say", lambda db, key, title, body, hours=20: env.said.append((key, title, body)))

    def compute(today, held):
        env.computed += 1
        return {"weights": copy.deepcopy(env.w), "all_opens": dict(ex.px), "info": {"gross": 0.5, "net": 0.1, "share": {}}, "funding": {}}
    monkeypatch.setattr(W, "_compute", compute)

    def put(**k):
        for a, b in k.items():
            r = db.get(SystemSetting, a)
            if r:
                r.value, r.updated_at = b, datetime.fromtimestamp(env.now / 1000, timezone.utc)
            else:
                db.add(SystemSetting(key=a, value=b, updated_at=datetime.fromtimestamp(env.now / 1000, timezone.utc)))
        db.commit()

    def tick(minutes=5):
        env.now += minutes * 60_000
        ex.now = env.now
        W._tick(db)
    env.put, env.tick = put, tick

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None): return datetime.fromtimestamp(env.now / 1000, tz)
    monkeypatch.setattr(W, "datetime", Clock)
    yield env


def qty(env): return {k: v[0] for k, v in env.ex.pos.items()}


def test_기본은_가상_성적만(e):
    e.tick()
    assert e.computed == 1 and not e.ex.sent and e.db.execute(select(BundleDay)).scalar_one().status == "SHADOW"
    e.tick()
    assert e.computed == 1 and V.active_run(e.db) is None
    e.ex.px["AUSDT"], e.now = 11.0, e.now + W.DAY
    e.tick()
    d0 = e.db.execute(select(BundleDay).order_by(BundleDay.day)).scalars().first()
    assert float(d0.paper_ret) == pytest.approx(0.3 * 0.1 - 0.3 * 0.0003 - 0.001 * 0.03, abs=1e-7) and not e.ex.sent


@pytest.mark.parametrize("bad", [{V.S_ACC: "0"}, {V.S_CAP: "0"}, {V.S_LOSS: "0"}, {V.S_LOSS: "nan"}, {V.S_LOSS: "2000"}, {V.S_CAP: "299"}, {V.S_MODE: "ON!"}, {V.S_MODE: "off"}, {V.S_LEV: "9"}])
def test_네_칸이_다_맞아야_주문(e, bad):
    e.put(**{**ON, **bad})
    e.tick()
    e.tick()
    assert not e.ex.sent and V.active_run(e.db) is None


def test_켜면_하루_한번_주문(e):
    e.put(**ON)
    e.tick()
    assert qty(e) == {("AUSDT", "LONG"): D("30"), ("BUSDT", "SHORT"): D("100")}
    n = len(e.ex.sent)
    for _ in range(5):
        e.tick()
    assert len(e.ex.sent) == n and e.computed == 1 and e.ex.lev == {"AUSDT": 10, "BUSDT": 10}
    assert {o["newClientOrderId"] for o in e.ex.sent} == set(e.db.execute(select(O.client_order_id)).scalars())
    # 다음 날: 뒤집기 · 빠지기 · 새 종목
    e.w, e.now = {"AUSDT": -0.1, "CUSDT": 0.1}, T0 + W.DAY + W.START_MS
    e.tick()
    assert qty(e) == {("AUSDT", "SHORT"): D("10"), ("CUSDT", "LONG"): D("1")}


@pytest.mark.parametrize("why", ["copy", "foreign", "primary", "testnet", "oneway", "small"])
def test_묶음_전용_계정이_아니면_시작_안함(e, why):
    a = e.db.get(ExchangeAccount, 2)
    a.copy_enabled, a.is_testnet, a.hedge_mode_enabled = why == "copy", why == "testnet", why != "oneway"
    if why == "foreign":
        e.ex.pos[("CUSDT", "LONG")] = (D("1"), D("100"))
    if why == "small":
        e.ex.wallet = D("250")
    e.put(**{**ON, **({V.S_ACC: "1"} if why == "primary" else {})})
    e.tick()
    assert not e.ex.sent and V.active_run(e.db) is None and e.said[-1][0] == "start"


def test_시간초과_주문은_다시_보내지_않고_조회한다(e):
    e.put(**ON)
    e.ex.fail["AUSDT"] = "timeout"
    e.tick()
    assert [o["symbol"] for o in e.ex.sent].count("AUSDT") == 1
    for _ in range(3):
        e.tick()
    assert [o["symbol"] for o in e.ex.sent].count("AUSDT") == 1 and [o["symbol"] for o in e.ex.sent].count("BUSDT") == 1
    assert V.ledger(e.db, 2) == {("AUSDT", "LONG"): D("30"), ("BUSDT", "SHORT"): D("100")}


def test_닿지_않은_주문은_LOST(e):
    e.put(**ON)
    e.ex.fail["AUSDT"] = "lost"
    e.tick()
    e.tick()
    e.tick()
    st = e.db.execute(select(O.status).where(O.symbol == "AUSDT").order_by(O.id)).scalars().all()
    assert st == ["LOST", "DONE"] and qty(e) == {("AUSDT", "LONG"): D("30"), ("BUSDT", "SHORT"): D("100")}      # 없다고 확인된 뒤에만, 딱 한 번 다시


def test_차단이면_멈췄다가_이어서(e):
    e.put(**ON)
    e.ex.fail["AUSDT"] = "ban"
    e.tick()
    assert not e.ex.sent and e.db.execute(select(O.status)).scalars().all() == ["PENDING", "PENDING"]
    e.tick()
    assert len(e.ex.sent) == 2 and len(qty(e)) == 2


def test_못_보낸_주문은_다음_날로_넘기지_않는다(e):
    e.put(**ON)
    e.ex.fail["AUSDT"] = "ban"
    e.tick()
    e.w, e.now = {"CUSDT": 0.2}, T0 + W.DAY + W.START_MS
    e.tick()
    assert qty(e) == {("CUSDT", "LONG"): D("2")}


def test_못_보낸_주문은_지금_가격과_평가액으로_다시_계산(e):
    e.put(**ON)
    e.ex.fail["AUSDT"] = "ban"
    e.tick()
    e.ex.px["AUSDT"], e.ex.wallet = 20.0, D("500")
    e.tick()
    assert qty(e) == {("AUSDT", "LONG"): D("7.5"), ("BUSDT", "SHORT"): D("50")} and e.computed == 1


def test_거절은_기록하고_나머지는_계속(e):
    e.put(**ON)
    e.ex.fail["AUSDT"] = "reject"
    e.tick()
    assert qty(e) == {("BUSDT", "SHORT"): D("100")} and e.db.execute(select(O.status).where(O.symbol == "AUSDT")).scalar_one() == "REJECTED"


def test_손실_한도면_모두_정리하고_멈춘다(e):
    e.put(**ON)
    e.tick()
    e.ex.px["AUSDT"] = 6.6                                          # −102
    e.tick()
    assert not e.ex.pos
    e.tick()
    r = e.db.execute(select(BundleRun)).scalar_one()
    assert r.stop_reason == "손실 한도" and r.stopped_at is not None and float(r.realized) == pytest.approx(-102)
    n = len(e.ex.sent)
    e.now += W.DAY
    e.tick()
    e.put(**{V.S_MODE: "on"})                                       # 같은 값을 다시 저장해도 풀리지 않는다
    e.tick()
    assert len(e.ex.sent) == n and V.active_run(e.db) is None
    e.put(**{V.S_MODE: "off"})
    e.tick()
    e.put(**{V.S_MODE: "on"})
    e.tick()
    assert V.active_run(e.db) is not None


@pytest.mark.parametrize("to", ["off", "shadow"])
def test_끄면_묶음_포지션만_정리(e, to):
    e.put(**ON)
    e.tick()
    e.ex.pos[("CUSDT", "LONG")] = (D("1"), D("100"))                # 사람이 연 다른 포지션
    e.ex.pos[("AUSDT", "LONG")] = (D("40"), D("10"))                # 같은 종목에 사람이 10 더 삼
    e.put(**{V.S_MODE: to})
    e.tick()
    e.tick()
    assert qty(e) == {("CUSDT", "LONG"): D("1"), ("AUSDT", "LONG"): D("10")} and V.active_run(e.db) is None


def test_설정이_이상해지면_정리도_새주문도_안함(e):
    e.put(**ON)
    e.tick()
    before = qty(e)
    e.put(**{V.S_MODE: "???"})
    e.now = T0 + W.DAY + W.START_MS
    e.w = {"CUSDT": 0.3}
    e.tick()
    assert qty(e) == before and V.active_run(e.db).stop_reason is None


def test_다른_포지션이_생기면_새로_사지_않고_줄이기만(e):
    e.put(**ON)
    e.tick()
    e.ex.pos[("CUSDT", "SHORT")] = (D("1"), D("100"))
    e.w, e.now = {"AUSDT": 0.1, "BTCUSDT": 0.2}, T0 + W.DAY + W.START_MS
    e.tick()
    assert qty(e) == {("AUSDT", "LONG"): D("10"), ("CUSDT", "SHORT"): D("1")} and any(k == "bad" for k, *_ in e.said)


def test_사람이_닫은_것은_장부에서_빠진다(e):
    e.put(**ON)
    e.tick()
    del e.ex.pos[("AUSDT", "LONG")]
    e.tick()
    assert V.ledger(e.db, 2) == {("BUSDT", "SHORT"): D("100")}


def test_계정번호가_바뀌면_새로_사지_않는다(e):
    e.put(**ON)
    e.tick()
    e.put(**{V.S_ACC: "3"})
    e.w, e.now = {"CUSDT": 0.3}, T0 + W.DAY + W.START_MS
    e.tick()
    assert ("CUSDT", "LONG") not in qty(e) and V.active_run(e.db).account_id == 2


def test_고아_감시는_묶음_몫만_봐준다(e):
    assert not V.owns(e.db, 2, "AUSDT", "LONG", "30")
    e.put(**ON)
    e.tick()
    assert V.owns(e.db, 2, "AUSDT", "LONG", "30") and V.owns(e.db, 2, "BUSDT", "SHORT", "-100")
    assert not V.owns(e.db, 2, "AUSDT", "LONG", "31") and not V.owns(e.db, 2, "AUSDT", "SHORT", "-1") and not V.owns(e.db, 1, "AUSDT", "LONG", "30")
    from app.services.zombie_guardian import _bundle_owns
    assert _bundle_owns(e.db, 2, "AUSDT", "LONG", D("30")) and not _bundle_owns(None, 2, "AUSDT", "LONG", D("30"))


def test_손익_기록은_이체를_빼고_겹치지_않게(e):
    e.put(**ON)
    e.tick()
    t = e.now
    e.ex.inc += [{"time": t, "incomeType": k, "income": v, "asset": "USDT", "symbol": "", "tranId": 900 + i} for i, (k, v) in enumerate((("TRANSFER", "500"), ("COMMISSION", "-1"), ("FUNDING_FEE", "-0.5")))]
    for _ in range(4):
        e.tick()
    assert float(V.active_run(e.db).realized) == pytest.approx(-1.5)


def test_손익_기록_여러_쪽(e, monkeypatch):
    run = NS(income_ts=T0, realized=D(0))
    rows = [{"time": T0 + i // 700, "incomeType": "COMMISSION", "income": "-1", "asset": "USDT", "symbol": "A", "tranId": i} for i in range(2500)]
    ex = NS(get_income=lambda *, start_time, end_time, limit: [x for x in rows if start_time <= x["time"] <= end_time][:limit])
    W._income(e.db, run, ex, T0 + 10 * W.DAY)
    assert float(run.realized) == -2500 and run.income_ts == T0 + 10 * W.DAY - 60_000


def test_시간대_밖이면_계산하지_않는다(e):
    e.now = T0 + W.START_MS - 10 * 60_000
    e.tick()
    e.now = T0 + W.LAST_MS
    e.tick()
    assert e.computed == 0


def test_화면_응답(e, monkeypatch):
    from app.api.v1.bundle_live import board
    e.put(**ON)
    e.tick()
    b = board(db=e.db, user_id=1)
    assert b["run"]["positions"] == 2 and b["today"]["long"] == 1 and b["ready"] and json.dumps(b, ensure_ascii=False)


def test_관제실_칸(e):
    from app.services import auto_control as A
    p = next(x for x in A.panels() if x.gate and x.gate.key == V.S_MODE)
    assert {c.key for c in p.ctls} == {V.S_ACC, V.S_CAP, V.S_LOSS, V.S_LEV} and p.gate.default == "shadow"


# ───────────── Codex 검토에서 나온 경우
def next_day(e, w):
    e.w, e.now = w, T0 + W.DAY + W.START_MS


def test_닫기가_거절되면_반대로_열지_않는다(e):
    e.put(**ON)
    e.tick()
    next_day(e, {"AUSDT": -0.3, "BUSDT": -0.2})
    e.ex.fail["AUSDT"] = "reject"
    e.tick()
    assert ("AUSDT", "SHORT") not in qty(e) and qty(e)[("AUSDT", "LONG")] == D("30")


def test_닫기_결과를_모르면_그_종목만_남기고_끄기는_듣는다(e):
    e.put(**ON)
    e.tick()
    next_day(e, {"AUSDT": 0.1, "BUSDT": -0.2})
    e.ex.fail["AUSDT"] = "timeout"
    keep, e.ex.get_order = e.ex.get_order, lambda **k: (_ for _ in ()).throw(BinanceAPIError("network error"))
    e.tick()
    e.put(**{V.S_MODE: "off"})
    e.tick()
    assert ("BUSDT", "SHORT") not in qty(e) and qty(e)[("AUSDT", "LONG")] == D("10") and V.active_run(e.db) is not None
    e.ex.get_order = keep
    e.tick()
    e.tick()
    assert not e.ex.pos and V.active_run(e.db) is None


def test_손익_기록이_막혀도_끄기와_평가손실_한도는_듣는다(e):
    e.put(**ON)
    e.tick()
    e.ex.get_income = lambda **k: (_ for _ in ()).throw(BinanceAPIError("down", status_code=500))
    e.ex.px["AUSDT"] = 6.0
    e.tick()
    assert not e.ex.pos


def test_계산하는_동안_다른_포지션이_생기면_안_산다(e, monkeypatch):
    e.put(**ON)
    old = W._compute

    def slow(today, held):
        e.ex.pos[("CUSDT", "LONG")] = (D("1"), D("100"))
        return old(today, held)
    monkeypatch.setattr(W, "_compute", slow)
    e.tick()
    assert qty(e) == {("CUSDT", "LONG"): D("1")}


def test_설정이_이상하면_기다리던_주문도_멈춘다(e):
    e.put(**ON)
    e.ex.fail["AUSDT"] = "ban"
    e.tick()
    e.put(**{V.S_CAP: "abc"})
    e.tick()
    assert not e.ex.sent
    e.put(**{V.S_MODE: "off"})                                       # 다른 칸이 이상해도 끄기는 듣는다
    e.tick()
    assert V.active_run(e.db) is None


def test_줄이기까지_하고_끊겨도_이어서_늘린다(e):
    e.put(**ON)
    e.tick()
    next_day(e, {"BUSDT": -0.2, "CUSDT": 0.3})
    e.ex.fail["CUSDT"] = "ban"
    e.tick()
    assert ("AUSDT", "LONG") not in qty(e) and ("CUSDT", "LONG") not in qty(e)
    e.tick()
    assert qty(e) == {("BUSDT", "SHORT"): D("100"), ("CUSDT", "LONG"): D("3")}


def test_나눠_닫는_중에_결과를_모르면_남은_조각을_안_보낸다(e, monkeypatch):
    e.put(**ON)
    e.tick()
    small = info()
    for x in small["symbols"]:
        x["filters"][1]["maxQty"] = "20"
    monkeypatch.setattr(e.ex, "get_exchange_info", lambda: small)
    keep, e.ex.get_order = e.ex.get_order, lambda **k: (_ for _ in ()).throw(BinanceAPIError("network error"))
    e.put(**{V.S_MODE: "off"})
    e.ex.fail["AUSDT"] = "timeout"
    e.tick()
    n = [o["symbol"] for o in e.ex.sent].count("AUSDT")
    e.tick()
    e.tick()
    assert [o["symbol"] for o in e.ex.sent].count("AUSDT") == n and qty(e)[("AUSDT", "LONG")] == D("10")
    e.ex.get_order = keep
    e.tick()
    e.tick()
    assert not e.ex.pos and V.active_run(e.db) is None


def test_켠_채_다른_칸이_이상해도_손실_한도는_듣는다(e):
    e.put(**ON)
    e.tick()
    e.put(**{V.S_CAP: "abc"})
    e.ex.px["AUSDT"] = 6.0
    e.tick()
    assert not e.ex.pos


# ───────────── Gemini 심판에서 나온 경우
def test_알림이_실패해도_정지는_남는다(e, monkeypatch):
    e.put(**ON)
    e.tick()
    from app.services import notification_service as N
    monkeypatch.setattr(W, "_say", REAL_SAY)
    e.kv.clear()
    monkeypatch.setattr(N.NotificationService, "send_system_alert", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    e.ex.px["AUSDT"] = 6.0
    e.tick()
    assert not e.ex.pos and e.db.execute(select(BundleRun.stop_reason)).scalar_one() == "손실 한도"


def test_체결을_모르는_닫기_뒤에는_열지_않고_장부가_안_어긋난다(e):
    e.put(**ON)
    e.tick()
    next_day(e, {"BUSDT": -0.2, "CUSDT": 0.3})
    e.ex.fail["AUSDT"] = "new"
    e.tick()
    assert ("CUSDT", "LONG") not in qty(e)
    e.tick()
    assert qty(e) == {("BUSDT", "SHORT"): D("100"), ("CUSDT", "LONG"): D("3")} == V.ledger(e.db, 2)


@pytest.mark.parametrize("key", [V.S_MODE, V.S_LEV])
def test_비운_칸은_기본값이_아니라_이상함(e, key):
    e.put(**ON)
    e.tick()
    n, have = len(e.ex.sent), qty(e)
    e.put(**{key: ""})
    e.now = T0 + W.DAY + W.START_MS
    e.w = {"CUSDT": 0.3}
    e.tick()
    assert len(e.ex.sent) == n and qty(e) == have and V.active_run(e.db).stop_reason is None


def test_모드_칸이_사라지면_멈추기만_한다(e):
    e.put(**ON)
    e.tick()
    have = qty(e)
    e.db.query(SystemSetting).filter(SystemSetting.key == V.S_MODE).delete()
    e.db.commit()
    e.tick()
    assert qty(e) == have and V.active_run(e.db).stop_reason is None


def test_계산하는_동안_끄면_안_산다(e, monkeypatch):
    e.put(**ON)
    old = W._compute

    def slow(today, held):
        e.put(**{V.S_MODE: "off"})
        return old(today, held)
    monkeypatch.setattr(W, "_compute", slow)
    e.tick()
    assert not e.ex.sent


def test_닫기가_닿지_않았으면_다시_닫는다(e):
    e.put(**ON)
    e.tick()
    next_day(e, {"BUSDT": -0.2})
    e.ex.fail["AUSDT"] = "lost"
    e.tick()
    e.tick()
    assert qty(e) == {("BUSDT", "SHORT"): D("100")}


def test_최대_수량이_한_칸보다_작은_종목은_규칙에서_뺀다():
    x = info()
    x["symbols"][0]["filters"][1]["maxQty"] = "0.05"
    assert "AUSDT" not in V.rules_of(x) and "BUSDT" in V.rules_of(x)


@pytest.mark.parametrize("seed", range(40))
def test_무작위_고장_속에서도_장부와_거래소가_같다(e, seed):
    """고장·가격·목표·끄기를 섞어 여러 날 돌린다: 장부 = 거래소 · 총노출 상한 · 정지 뒤 새로 열지 않음 · 고장이 그치면 끝까지 정리."""
    import random
    r = random.Random(seed)
    e.put(**{**ON, V.S_LOSS: "300"})
    for i in range(14):
        if r.random() < 0.5:
            e.ex.fail[r.choice(list(PX))] = r.choice(["reject", "ban", "lost", "timeout", "new"])
        if r.random() < 0.4:
            s = r.choice(list(PX))
            e.ex.px[s] = round(e.ex.px[s] * r.uniform(0.85, 1.18), 4)
        if r.random() < 0.3:
            next_day(e, {s: round(r.uniform(-0.6, 0.6), 3) for s in r.sample(list(PX), 3)}) if i < 1 else setattr(e, "w", {s: round(r.uniform(-0.6, 0.6), 3) for s in r.sample(list(PX), 3)}) or setattr(e, "now", (e.now // W.DAY + 1) * W.DAY + W.START_MS)
        run = V.active_run(e.db)
        stopped, before = run is not None and run.stop_reason is not None, qty(e)
        e.tick()
        led = V.ledger(e.db, 2)
        assert all(v >= 0 for v in led.values())
        if not e.db.execute(select(O.id).where(O.status == "SENT")).first():
            assert {k: v for k, v in led.items() if v} == qty(e)
        if stopped:
            assert all(v <= before.get(k, D(0)) for k, v in qty(e).items())
    e.ex.fail.clear()
    e.put(**{V.S_MODE: "off"})
    for _ in range(4):
        e.tick()
    assert not e.ex.pos and V.active_run(e.db) is None


def test_계산하는_동안_손실_한도를_넘으면_새로_열지_않는다(e, monkeypatch):
    e.put(**ON)
    e.tick()
    old = W._compute

    def slow(today, held):
        e.ex.px["AUSDT"] = 6.0
        return old(today, held)
    monkeypatch.setattr(W, "_compute", slow)
    next_day(e, {"AUSDT": 0.3, "BUSDT": -0.2, "CUSDT": 0.3})
    n = len(e.ex.sent)
    e.tick()
    assert not e.ex.pos and all(o["symbol"] != "CUSDT" for o in e.ex.sent[n:])


def test_보유_종목의_가격을_모르면_아무것도_새로_열지_않는다(e):
    e.put(**ON)
    e.tick()
    next_day(e, {"AUSDT": 0.3, "BUSDT": -0.2, "CUSDT": 0.3})
    e.ex.get_ticker_prices = lambda: [{"symbol": s, "price": "0" if s == "AUSDT" else str(p)} for s, p in e.ex.px.items()]
    keep, e.ex.get_position_risk = e.ex.get_position_risk, lambda: [{**x, "markPrice": "0"} for x in keep()]
    e.tick()
    assert ("CUSDT", "LONG") not in qty(e)


def test_티커가_없으면_표시가로_센다(e):
    e.put(**ON)
    e.tick()
    next_day(e, {"AUSDT": 0.3, "BUSDT": -0.2, "CUSDT": 0.3})
    e.ex.get_ticker_prices = lambda: [{"symbol": s, "price": str(p)} for s, p in e.ex.px.items() if s != "AUSDT"]
    e.tick()
    assert qty(e)[("CUSDT", "LONG")] == D("3")


def test_같은_날_껐다_켜도_두_번_사지_않는다(e):
    e.put(**ON)
    e.tick()
    e.put(**{V.S_MODE: "off"})
    e.ex.fail["AUSDT"] = "lost"                                          # 정리 주문이 닿지 않아 LOST 가 되는 경우까지
    for _ in range(4):
        e.tick()
    assert not e.ex.pos and V.active_run(e.db) is None
    n = len(e.ex.sent)
    e.put(**{V.S_MODE: "on"})
    e.tick()
    e.tick()
    assert len(e.ex.sent) == n and V.active_run(e.db) is not None
    e.now = T0 + W.DAY + W.START_MS
    e.tick()
    assert len(qty(e)) == 2


@pytest.mark.parametrize("err", [dict(status_code=429, code=-1003), dict(status_code=503, code=-1008)])
def test_레버리지_설정의_잠깐_장애는_거절이_아니다(e, err):
    e.put(**ON)
    keep, calls = e.ex.change_leverage, []
    e.ex.change_leverage = lambda **k: calls.append(1) or (_ for _ in ()).throw(BinanceAPIError("busy", **err))
    e.tick()
    assert len(calls) == 1 and not e.ex.sent
    e.ex.change_leverage = keep
    e.tick()
    assert len(qty(e)) == 2


def test_꺼진_계정이면_거래소를_부르지_않고_안내한다(e, monkeypatch):
    e.db.get(ExchangeAccount, 2).is_active = False
    e.db.commit()
    e.put(**ON)
    monkeypatch.setattr(W, "_client", lambda acc: (_ for _ in ()).throw(AssertionError("부르면 안 됨")))
    e.tick()
    assert any(k == "start" for k, *_ in e.said)
