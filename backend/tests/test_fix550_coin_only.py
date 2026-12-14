"""Fix 550 — 급등 정점 1번·3번은 코인 종목만(주식형 병합 = 가짜 급등)."""
import json

import pytest

from app.services import pump_flip_live as L
from app.workers import pump_flip_i4_live_worker as LW
from app.workers import pump_flip_worker as W
from tests.test_fix506_507_pump_flip_watch_retry import H4, _env, pump_series

ROWS = [("COINUSDT", {"underlyingType": "COIN"}, "PERPETUAL"), ("SNXXUSDT", {"underlyingType": "EQUITY"}, "TRADIFI_PERPETUAL"),
        ("CYPHUSDT", None, "TRADIFI_PERPETUAL"), ("OLDUSDT", None, "PERPETUAL")]


class DB:
    def __init__(self, rows=ROWS, boom=False):
        self.rows, self.boom, self.rolled = rows, boom, 0

    def execute(self, q):
        if self.boom:
            raise RuntimeError("db")
        want = set(next(iter(q.compile().params.values())))
        return type("R", (), {"all": lambda s: [r for r in self.rows if r[0] in want]})()

    def rollback(self):
        self.rolled += 1


def test_watch_drops_only_known_non_coins():
    syms = {"COINUSDT", "SNXXUSDT", "CYPHUSDT", "OLDUSDT", "NEWUSDT"}
    assert L.non_coin_symbols(DB(), syms) == {"SNXXUSDT", "CYPHUSDT"}                     # 모르는 새 종목은 계속 감시
    assert L.non_coin_symbols(DB(), set()) == set()
    bad = DB(boom=True)
    assert L.non_coin_symbols(bad, syms) == set() and bad.rolled == 1                     # 조회 실패 = 감시는 계속


def test_order_needs_confirmed_coin():
    assert L.confirmed_coin(DB(), "COINUSDT") == (True, "") and L.confirmed_coin(DB(), "OLDUSDT")[0]
    for s in ("SNXXUSDT", "CYPHUSDT", "NEWUSDT"):
        ok, why = L.confirmed_coin(DB(), s)
        assert not ok and why
    bad = DB(boom=True)
    ok, why = L.confirmed_coin(bad, "COINUSDT")
    assert not ok and "확인 실패" in why and bad.rolled == 1                               # 모르면 주문하지 않는다


@pytest.mark.parametrize("fam", [L.FAM_4H, L.FAM_I4])
def test_order_path_stops_before_open_live(monkeypatch, fam):
    called = []
    monkeypatch.setattr(L, "open_live", lambda *a, **k: called.append(a) or (True, "#1"))
    monkeypatch.setattr(L, "live_params", lambda db, f: {"ok": True})
    monkeypatch.setattr(W, "_last_price", lambda bc, s: 100.0)
    ev = {"t": W._now_ms() - 60_000}
    assert LW._order(DB(), None, L, "SNXXUSDT", ev, fam)[0] is False and called == []
    assert LW._order(DB(), None, L, "COINUSDT", ev, fam) == (True, "#1") and len(called) == 1


@pytest.mark.parametrize("retry", [False, True])
def test_watcher_skips_stock_but_finishes_open_state(monkeypatch, retry):
    bars = pump_series()
    now = bars[-1]["t"] + H4 + 4 * 60_000
    calls: list = []
    r = _env(monkeypatch, now, bars, calls)
    monkeypatch.setattr(L, "non_coin_symbols", lambda db, syms: {"SNXXUSDT", "WAITUSDT"} & set(syms))
    for s in ("XUSDT", "SNXXUSDT", "WAITUSDT"):
        r.setex(f"pumpflip:arm:{s}", 3600, "1")
    r.setex("pumpflip:state:WAITUSDT", 3600, json.dumps({"mode": "WATCH", "sig_t": bars[-3]["t"], "last_sig_t": bars[-3]["t"], "hi7": 1e9, "peak": 1e9, "bars": 1,
                                                           "prior": True, "low": 1.0, "last4": bars[-2]["t"]}))
    stat = W.run_pump_flip_once(retry=retry)
    seen = {c[0] for c in calls} - {"ticker"}
    assert seen == {"XUSDT", "WAITUSDT"}                                                    # 주식형은 새로 보지 않고, 이미 대기 중이던 것은 끝까지
    assert (stat["armed"], stat["non_coin"]) == (1, 2)


def test_split_inside_bar_is_why_we_need_this():
    """SNXX 12/08 — 병합이 4시간봉 안에서 일어나면 봉 사이 틈 검사(Fix 532)로는 못 거른다."""
    from app.services import pump_flip as PF
    c = [2.0] * 60
    b = [{"t": i * H4, "o": x, "h": x * 1.02, "l": x * .98, "c": x * (1.002 if i % 2 else .998)} for i, x in enumerate(c)]
    b.append({"t": 60 * H4, "o": 2.03, "h": 17.55, "l": 2.0, "c": 17.35})
    b.append({"t": 61 * H4, "o": 17.35, "h": 17.93, "l": 17.0, "c": 17.78})
    b.append({"t": 62 * H4, "o": 17.78, "h": 17.9, "l": 16.9, "c": 17.36})
    assert PF.is_peak_signal(PF.indicators(b), 62, PF.Params())
