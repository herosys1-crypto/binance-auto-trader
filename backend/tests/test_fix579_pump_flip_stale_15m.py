"""Fix 579: 15분봉 응답이 오류 없이 묵거나(끝 봉 빠짐) 비어 올 때 — 청산을 확인 못 한 채 다음 마감 봉을 넘기지 않고, 4hx 실주문도 안 한다."""
from unittest import mock

import pytest

pytest.importorskip("hypothesis")
from app.services import pump_flip as PF  # noqa: E402
from app.workers import pump_flip_tf_worker as T  # noqa: E402
from app.workers import pump_flip_worker as W  # noqa: E402
from tests.properties.test_pbt_pump_flip_open_catchup import M15, WORKERS, _forced, _strip, _world  # noqa: E402

KINDS = sorted(WORKERS)
H4 = W.H4


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("side", ["SHORT", "LONG"])
def test_held_exit_hidden_by_stale_15m_does_not_lose_reentry(kind, side):
    """보유 중 손절 봉이 응답에서 빠진 채 다음 마감 → 예전엔 그 마감을 「보유 중」으로 넘겨 재진입을 잃었다."""
    per = WORKERS[kind][0] // M15
    path = [0] * (per - 1) + [2, 0]                           # 다음 마감 직전 봉에서 손절 → 그 마감에서 재진입
    run, st0, first, _, _ = _world(kind, 1, path, side)
    with mock.patch.object(PF, "on_4h_close", _forced(side)):
        s, ev0 = run(dict(st0), first + 60_000)
        s, ev1 = run(dict(s), first + per * M15 + 60_000, lambda t: t < first + (per - 1) * M15)
        s, ev2 = run(dict(s), first + (per + 1) * M15 + 60_000)
        whole, evw = run(dict(st0), first + (per + 1) * M15 + 60_000)
    assert [e["type"] for e in ev0] == ["open"] and ev1 == []
    assert [e["type"] for e in ev2] == ["close", "open"]
    assert ev0 + ev2 == evw and _strip(s) == _strip(whole)


@pytest.mark.parametrize("kind", KINDS)
def test_exchange_gap_is_not_stale(kind):
    """거래소에 봉이 없는 빈 곳(뒤 봉이나 진행 중 봉은 왔음)은 묵은 것이 아니다 — 기다리지 않고 넘어간다."""
    per = WORKERS[kind][0] // M15
    path = [0] * (per + 2)
    run, st0, first, _, _ = _world(kind, 1, path, "SHORT")
    with mock.patch.object(PF, "on_4h_close", _forced("SHORT")):
        s, ev = run(dict(st0), first + (per + 2) * M15 + 60_000, lambda t: t != first + (per - 1) * M15)
        assert [e.get("unchecked15") for e in ev] == [None]
        assert (s.get("last4") or s.get("lastb")) == first + (per * M15) - WORKERS[kind][0]


@pytest.mark.parametrize("partial_h,later_h", [(1.005, 1.2), (1.2, 1.2)])
def test_unfinished_tail_bar_is_not_trusted(partial_h, later_h):
    """묵은 응답의 마지막 봉은 만들어지던 중의 값일 수 있다(duel 감사) — 쓰지 않고 다음 회차에 다시 받아 완성된 값으로 판정한다."""
    t0 = 1_760_000_000_000 // H4 * H4
    st0 = {"mode": "SHORT", "entry": 1.0, "entry_t": t0, "sl": 1.1, "tp": 0.9, "last4": t0 - H4, "last15": t0 - M15}
    now = t0 + 2 * M15 + 60_000

    def bar(k, h):
        return [t0 + k * M15, 1.0, h, 0.995, 1.0, 0, 0, 0]
    s, ev = W.process_symbol("XUSDT", st0, lambda *a: [bar(0, 1.005), bar(1, partial_h)], now, PF.Params())
    assert ev == [] and s["last15"] == t0                     # 확정된 0번 봉까지만
    s, ev = W.process_symbol("XUSDT", s, lambda *a: [bar(1, later_h), bar(2, 1.0)], now, PF.Params())
    assert [(e["why"], e["t"]) for e in ev] == [("손절", t0 + 2 * M15)]


@pytest.mark.parametrize("how", ["ok", "empty", "tail", "no_forming", "gap_forming"])
def test_4hx_live_not_chased_when_15m_stale(monkeypatch, how):
    """회차 전체: 진입 뒤 최신 15분봉이 안 온 회차는 4hx 실주문 0(현재가 조회도 0) · 다 왔거나 진행 중 봉이 왔으면 1번."""
    import app.integrations.binance.client as C
    from app.services import pump_flip_live as L
    from tests.test_fix509_pump_flip_tf import _env
    close = 1_760_000_000_000 // H4 * H4
    opened, prices = [], []
    now = close + 2 * M15                                     # 마감된 15분봉 2개(0·1번) · 진입 30분 = 쫓을 수 있는 끝
    r, rec = _env(monkeypatch, now, {}, [], mode="on")
    have = {"ok": [0, 1, 2], "empty": [], "tail": [0], "no_forming": [0, 1], "gap_forming": [0, 2]}[how]

    def klines(self, symbol, interval, limit, start_time=None):
        if interval == "4h":
            return [[close - k * H4, 1.0, 1.01, 0.99, 1.0, 0, close - (k - 1) * H4 - 1, 0] for k in range(170, -1, -1)]      # 끝 = 진행 중 봉 — 있어야 마지막 마감 봉이 확정(Fix 582)
        return [[close + k * M15, 1.0, 1.005, 0.995, 1.0, 0, close + (k + 1) * M15 - 1, 0] for k in have]
    monkeypatch.setattr(C.BinanceClient, "get_klines", klines)
    monkeypatch.setattr(W, "_last_price", lambda bc, sym: prices.append(sym) or 1.0)
    monkeypatch.setattr(L, "open_live", lambda db, sym, e, live, price_now=None, fam=None: opened.append(sym) or (True, "#1"))
    monkeypatch.setattr(L, "live_params", lambda db, fam=L.FAM_4H: {"ok": fam.key == "pumpflip4hx", "why": ""})
    monkeypatch.setattr(PF, "on_4h_close", _forced("SHORT"))
    r.set("pumpflip:arm:XUSDT", "1")
    T.run_family("4hx")
    assert [x[1] for x in rec] == ["open"]                    # 그림자 진입 기록은 그대로 그 회차에
    want = ["XUSDT"] if how in ("ok", "gap_forming") else []
    assert opened == want and prices == want
