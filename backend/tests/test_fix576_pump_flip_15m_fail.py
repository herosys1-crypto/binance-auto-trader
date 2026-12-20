"""Fix 576: 진입 직후의 15분봉 요청이 실패해도 진입은 그 회차에 기록한다 (Fix 567 이 남긴 틈).

Fix 567 은 늦은 회차에 진입하면 15분봉을 바로 받는데, 그 요청이 실패하면 예외가 종목 회차 전체를 버려 진입 기록까지 다음 회차로 밀렸다.
이제 진입한 봉까지 처리한 상태로 멈추고, 다음 회차가 진입 시각부터 순서대로 이어 본다. 청산을 확인 못 한 진입은 실주문으로 쫓지 않는다.
"""
from unittest import mock

import pytest

from app.services import pump_flip as PF
from app.workers import pump_flip_tf_worker as T
from app.workers import pump_flip_worker as W
from tests.properties.test_pbt_pump_flip_open_catchup import WORKERS, _forced, _world

M15 = W.M15


def _clean(evs):
    return [{k: v for k, v in e.items() if k != "unchecked15"} for e in evs]


def _failing(kind, lag, path, side, err, where="fetch"):
    """15분봉이 err 로 실패하는 세상(where = 요청 자체 / 응답 변환). 반환 (실패하는 run, 정상 run, st0, 첫 진입 시각, now, 마감 봉 커서 이름)."""
    run, st0, first, _, _ = _world(kind, lag, path, side)
    fam = WORKERS[kind][1]
    mod = W if fam is None else T
    real_rows, real_ps = W._rows_to_bars, mod.process_symbol

    def bad_rows(rows, iv, now):
        if iv == M15:
            raise err
        return real_rows(rows, iv, now)

    def bad_fetch_ps(sym, st, fetch, *a):
        def f(s, iv, n, start=None):
            if iv == "15m":
                raise err
            return fetch(s, iv, n, start)
        return real_ps(sym, st, f, *a)

    def run_bad(s, now):
        patch = mock.patch.object(mod, "process_symbol", bad_fetch_ps) if where == "fetch" else mock.patch.object(W, "_rows_to_bars", bad_rows)
        with patch:
            return run(s, now)
    return run_bad, run, st0, first, first + len(path) * M15 + 60_000, "last4" if fam is None else "lastb"


@pytest.mark.parametrize("kind", sorted(WORKERS))
@pytest.mark.parametrize("err", [RuntimeError("timeout"), W.Banned()])
@pytest.mark.parametrize("where", ["fetch", "rows"])
def test_open_is_recorded_when_15m_request_fails(kind, err, where):
    run_bad, run, st0, first, now, cur = _failing(kind, 0, [0, 1, 0], "SHORT", err, where)
    with mock.patch.object(PF, "on_4h_close", _forced("SHORT")):
        st1, ev1 = run_bad(dict(st0), now)
        assert [e["type"] for e in ev1] == ["open"] and ev1[0]["unchecked15"] is True
        assert st1["mode"] == "SHORT" and st1["last15"] == first - M15       # 다음 회차가 진입 시각부터 본다
        st2, ev2 = run(dict(st1), now)
        whole, evw = run(dict(st0), now)
    assert [e["type"] for e in ev2] == ["close"] and ev2[0]["t"] == first + 2 * M15
    assert _clean(ev1 + ev2) == evw and st2 == whole
    assert "unchecked15" not in evw[0]


@pytest.mark.parametrize("kind", sorted(WORKERS))
def test_backlog_stops_at_the_open_bar_and_resumes_in_order(kind):
    """봉이 밀린 회차: 실패 뒤 다음 마감 봉으로 넘어가면 청산 뒤 재진입을 놓친다 — 진입한 봉에서 멈춰야 한다."""
    per = WORKERS[kind][0] // M15
    path = [1] + [0] * (2 * per)                            # 첫 15분봉에서 익절 → 다음 마감에 재진입
    run_bad, run, st0, first, now, cur = _failing(kind, 2, path, "SHORT", RuntimeError("x"))
    with mock.patch.object(PF, "on_4h_close", _forced("SHORT")):
        st1, ev1 = run_bad(dict(st0), now)
        assert [e["type"] for e in ev1] == ["open"] and st1[cur] == first - WORKERS[kind][0]
        _, ev2 = run(dict(st1), now)
        _, evw = run(dict(st0), now)
    assert [e["type"] for e in evw] == ["open", "close", "open"]
    assert _clean(ev1 + ev2) == evw


@pytest.mark.parametrize("kind", sorted(WORKERS))
@pytest.mark.parametrize("err", [RuntimeError("x"), W.Banned()])
def test_failure_while_already_in_position_still_keeps_state(kind, err):
    """이미 포지션이 있던 회차의 실패는 지금까지대로 — 예외가 나가고 상태는 안 바뀐다."""
    run_bad, run, st0, first, now, _ = _failing(kind, 0, [0, 0], "SHORT", err)
    with mock.patch.object(PF, "on_4h_close", _forced("SHORT")):
        st1, _ev = run_bad(dict(st0), now)
        before = dict(st1)
        with pytest.raises(type(err)):
            run_bad(st1, now)
    assert st1 == before


@pytest.mark.parametrize("how", ["ok", "error", "ban"])
def test_4hx_live_end_to_end(monkeypatch, how):
    """처리 함수를 바꿔치지 않고 회차 전체: 15분봉 실패 → 그 회차·다음 회차 모두 실주문 0 (현재가 조회도 없음). 정상이면 1번(양성 대조)."""
    import app.integrations.binance.client as C
    from app.services import pump_flip_live as L
    from tests.test_fix509_pump_flip_tf import _env
    H4 = W.H4
    close = 1_760_000_000_000 // H4 * H4
    clock, ban, fail, opened, prices = [close + 20 * 60_000], [0], [how != "ok"], [], []
    r, rec = _env(monkeypatch, clock[0], {}, [], mode="on")
    monkeypatch.setattr(W, "_now_ms", lambda: clock[0])
    monkeypatch.setattr(C, "get_ip_ban_remaining_sec", lambda: ban[0])

    def klines(self, symbol, interval, limit, start_time=None):
        if interval == "4h":
            return [[close - k * H4, 1.0, 1.01, 0.99, 1.0, 0, close - (k - 1) * H4 - 1, 0] for k in range(170, -1, -1)]      # 끝 = 진행 중 봉 — 있어야 마지막 마감 봉이 확정(Fix 582)
        if fail[0]:
            ban[0] = 60 if how == "ban" else 0          # 거래소 418 = Banned 가 아닌 클라이언트 예외 + 차단 표시
            raise RuntimeError("418" if how == "ban" else "timeout")
        return [[close + k * M15, 1.0, 1.005, 0.995, 1.0, 0, close + (k + 1) * M15 - 1, 0] for k in range(8) if start_time is None or close + k * M15 >= start_time]
    monkeypatch.setattr(C.BinanceClient, "get_klines", klines)
    monkeypatch.setattr(W, "_last_price", lambda bc, sym: prices.append(sym) or 1.0)
    monkeypatch.setattr(L, "open_live", lambda db, sym, e, live, price_now=None, fam=None: opened.append(sym) or (True, "#1"))
    monkeypatch.setattr(L, "live_params", lambda db, fam=L.FAM_4H: {"ok": fam.key == "pumpflip4hx", "why": ""})
    monkeypatch.setattr(PF, "on_4h_close", _forced("SHORT"))
    r.set("pumpflip:arm:XUSDT", "1")
    stat = T.run_family("4hx")
    assert [x[1] for x in rec] == ["open"]                                   # 진입은 그 회차에 기록
    assert stat["skipped"] == ("ip_ban_mid" if how == "ban" else None)       # 한 종목뿐(마지막)이어도 차단이 남는다
    want = ["XUSDT"] if how == "ok" else []
    assert opened == want and prices == want
    clock[0] += M15
    fail[0], ban[0] = False, 0
    T.run_family("4hx")
    assert [x[1] for x in rec] == ["open"] and opened == want                # 다음 회차: 진입이 다시 나오지 않고 뒤늦게 쫓지도 않는다


def test_4hx_live_does_not_chase_unchecked_open(monkeypatch):
    from app.services import pump_flip_live as L
    from tests.test_fix509_pump_flip_tf import _env
    now = 1_760_000_000_000
    opened = []
    r, _rec = _env(monkeypatch, now, {}, [], mode="on")
    op = {"type": "open", "side": "SHORT", "price": 100.0, "sl": 120.0, "tp": 87.5, "t": now - 20 * 60_000, "sig_t": 0, "unchecked15": True}
    r.set("pumpflip:arm:XUSDT", "1")
    monkeypatch.setattr(T, "process_symbol", lambda sym, st, fetch, now, p, fam: (st, [op]))
    monkeypatch.setattr(W, "_last_price", lambda bc, sym: 100.0)
    monkeypatch.setattr(L, "open_live", lambda db, sym, e, live, price_now=None, fam=None: opened.append(sym) or (True, "#1"))
    monkeypatch.setattr(L, "live_params", lambda db, fam=L.FAM_4H: {"ok": fam.key == "pumpflip4hx", "why": ""})
    T.run_family("4hx")
    assert opened == []
    del op["unchecked15"]
    r.delete("pumpflip4hx:state:XUSDT")
    T.run_family("4hx")
    assert opened == ["XUSDT"]


@pytest.mark.parametrize("which", ["4h", "4hx"])
@pytest.mark.parametrize("banned", [True, False])
def test_ban_after_open_saves_then_stops_cycle(monkeypatch, which, banned):
    """차단으로 실패한 진입은 저장하고 그 회차를 멈춘다(통계에 남김). 차단이 아닌 실패면 다음 종목을 계속 본다."""
    import app.integrations.binance.client as C
    now, seen = 1_760_000_000_000, []
    if which == "4h":
        from tests.test_fix506_507_pump_flip_watch_retry import _env
        mod, r, key = W, _env(monkeypatch, now, [], []), "pumpflip"
    else:
        from tests.test_fix509_pump_flip_tf import _env
        mod, (r, _rec), key = T, _env(monkeypatch, now, {}, []), "pumpflip4hx"
    ban = [0]
    monkeypatch.setattr(C, "get_ip_ban_remaining_sec", lambda: ban[0])
    for s in ("AUSDT", "BUSDT"):
        r.set(f"pumpflip:arm:{s}", "1")
    op = {"type": "open", "side": "SHORT", "price": 1.0, "sl": 1.1, "tp": 0.9, "t": now - 20 * 60_000, "sig_t": 0, "unchecked15": True}

    def fake(sym, *a):
        seen.append(sym)
        if banned:
            ban[0] = 60
        return {"mode": "SHORT", "entry": 1.0, "entry_t": op["t"], "sl": 1.1, "tp": 0.9}, [dict(op)]
    monkeypatch.setattr(mod, "process_symbol", fake)
    stat = W.run_pump_flip_once() if which == "4h" else T.run_family("4hx")
    assert len(seen) == (1 if banned else 2)
    assert stat["skipped"] == ("ip_ban_mid" if banned else None)
    assert stat["events"] == len(seen)
    assert r.get(f"{key}:state:{seen[0]}")                                   # 멈추기 전에 상태를 저장했다
