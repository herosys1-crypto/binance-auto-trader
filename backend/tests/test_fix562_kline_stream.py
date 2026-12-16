"""Fix 562 공용 봉 저장소 — 단위 시험 (주문·네트워크 없음)."""
from __future__ import annotations

import json

from app.services import ws_klines as K
from app.workers import market_kline_stream as M

H1, H4 = K.H1, K.H4
T0 = 20800 * 86_400_000


def _row(t, o=1.0, h=1.1, l=0.9, c=1.0, v=5.0):
    return [t, str(o), str(h), str(l), str(c), str(v), t + H1 - 1, "0", 1, "0", "0", "0"]


class MemStore:
    def __init__(self):
        self.d = {}
        self.fail = False

    def load(self, sym, iv):
        return self.d.get((sym, iv))

    def save(self, sym, iv, d):
        if self.fail:
            raise RuntimeError("down")
        self.d[(sym, iv)] = json.loads(json.dumps(d))


def _book(now):
    return M.BarBook(MemStore(), now=lambda: now[0])


def test_parse_event_only_closed():
    k = {"t": T0, "T": T0 + H1 - 1, "s": "ABCUSDT", "i": "1h", "o": "1", "h": "2", "l": "0.5", "c": "1.5", "v": "9", "x": True}
    msg = {"stream": "abcusdt@kline_1h", "data": {"e": "kline", "s": "ABCUSDT", "k": k}}
    assert K.parse_event(msg) == ("ABCUSDT", "1h", {"t": T0, "o": 1.0, "h": 2.0, "l": 0.5, "c": 1.5, "v": 9.0})
    assert K.parse_event({"data": {"e": "kline", "s": "ABCUSDT", "k": {**k, "x": False}}}) is None
    assert K.parse_event({"data": {"e": "kline", "s": "ABCUSDT", "k": {**k, "i": "5m"}}}) is None
    assert K.parse_event({"data": {"e": "kline", "s": "ABCUSDT", "k": {**k, "h": "0.1"}}}) is None     # 고가 < 시가 = 깨짐
    assert K.parse_event({"result": None, "id": 1}) is None


def test_sub_messages_chunks():
    syms = [f"S{i}USDT" for i in range(250)]
    ms = K.sub_messages(syms, chunk=100)
    assert [len(m["params"]) for m in ms] == [100, 100, 50]
    assert ms[0]["params"][0] == "s0usdt@kline_1h" and [m["id"] for m in ms] == [1, 2, 3]


def test_book_ws_close_event_kept_even_if_clock_early():
    now = [T0 + H1 - 50]                                     # 이 서버 시계가 거래소보다 50ms 늦음
    b = _book(now)
    b.add_ws("ABCUSDT", "1h", {"t": T0, "o": 1, "h": 1.2, "l": 0.8, "c": 1.1, "v": 3})
    assert K.unpack(b.store.d[("ABCUSDT", "1h")])[-1]["t"] == T0


def test_book_builds_4h_when_window_complete():
    now = [T0 + 4 * H1 + 10]
    b = _book(now)
    for k in range(4):
        b.add_ws("ABCUSDT", "1h", {"t": T0 + k * H1, "o": 1 + k, "h": 10, "l": 0.5, "c": 2 + k, "v": 1})
    h4 = K.unpack(b.store.d[("ABCUSDT", "4h")])
    assert h4 == [{"t": T0, "o": 1.0, "h": 10.0, "l": 0.5, "c": 5.0, "v": 4.0}]


def test_book_save_failure_not_marked_done():
    now = [T0 + 3 * H1]
    b = _book(now)
    b.store.fail = True
    b.add_ws("ABCUSDT", "1h", {"t": T0, "o": 1, "h": 1.2, "l": 0.8, "c": 1.1, "v": 3})
    assert b.behind("ABCUSDT", "1h") == -1 and b.stat["save_fail"] == 1 and ("ABCUSDT", "1h") not in b.store.d


def test_filler_initial_and_tail():
    now = [T0 + 600 * H1 + 5]
    b = _book(now)
    calls = []

    def fetch(sym, iv, limit, start):
        calls.append((iv, limit, start))
        step = K.STEP[iv]
        last = K.last_closed_start(now[0], step)
        first = start if start is not None else last - (limit - 2) * step
        return [_row(t) for t in range(first, last + 2 * step, step)][:limit]

    f = M.Filler(b, fetch, lambda: False, pace_s=0, sleep=lambda s: None)
    assert f.fill("ABCUSDT") == "ok"
    assert calls == [("1h", 499, None), ("4h", 300, None)]
    assert b.behind("ABCUSDT", "1h") is None and b.behind("ABCUSDT", "4h") is None
    now[0] += 3 * H1                                         # 3시간 비었음 → 1시간봉만 꼬리 메우기
    calls.clear()
    assert f.fill("ABCUSDT") == "ok"
    assert calls[0][0] == "1h" and calls[0][2] == K.last_closed_start(now[0] - 3 * H1, H1) + H1
    assert b.behind("ABCUSDT", "1h") is None


def test_filler_stops_when_banned():
    b = _book([T0 + 10 * H1])
    called = []
    f = M.Filler(b, lambda *a: called.append(a) or [], lambda: True, pace_s=0, sleep=lambda s: None)
    assert f.fill("ABCUSDT") == "ban" and called == [] and f.stat["skipped_ban"] == 1


def test_coin_universe_filters():
    info = {"symbols": [
        {"symbol": "AUSDT", "quoteAsset": "USDT", "contractType": "PERPETUAL", "status": "TRADING", "underlyingType": "COIN"},
        {"symbol": "BUSDT", "quoteAsset": "USDT", "contractType": "PERPETUAL", "status": "SETTLING", "underlyingType": "COIN"},
        {"symbol": "CUSDT", "quoteAsset": "USDT", "contractType": "PERPETUAL", "status": "TRADING", "underlyingType": "EQUITY"},
        {"symbol": "DUSDC", "quoteAsset": "USDC", "contractType": "PERPETUAL", "status": "TRADING", "underlyingType": "COIN"},
        {"symbol": "EUSDT", "quoteAsset": "USDT", "contractType": "PERPETUAL", "status": "TRADING", "underlyingType": "COIN",
         "underlyingSubType": ["TRADFI"]},
    ]}
    assert M.coin_universe(info) == ["AUSDT"]


def test_low_priority_caller_registered():
    from app.integrations.binance.weight_priority import LOW_PRIORITY_CALLERS
    assert M.CALLER in LOW_PRIORITY_CALLERS


def test_testnet_keys_separate():
    assert M.PREFIX[True] != M.PREFIX[False] and M.WS_BASE[True] != M.WS_BASE[False]


def test_short_store_refetched_from_start():
    """웹소켓이 먼저 몇 봉만 넣었어도(처음 채우기 전) 4시간봉·1시간봉 모두 처음부터 받는다."""
    now = [T0 + 600 * H1 + 5]
    b = _book(now)
    last = K.last_closed_start(now[0], H1)
    for k in range(3, -1, -1):
        b.add_ws("ABCUSDT", "1h", {"t": last - k * H1, "o": 1, "h": 1.2, "l": 0.8, "c": 1.1, "v": 3})
    assert b.behind("ABCUSDT", "1h") == -1 and b.behind("ABCUSDT", "4h") == -1


def test_new_listing_not_refetched_every_hour():
    now = [T0 + 600 * H1 + 5]
    b = _book(now)
    calls = []
    last = K.last_closed_start(now[0], H1)

    def fetch(sym, iv, limit, start):
        calls.append(iv)
        step = K.STEP[iv]
        lc = K.last_closed_start(now[0], step)
        return [_row(t) for t in range(lc - 39 * step, lc + 2 * step, step)]     # 상장 40봉뿐

    f = M.Filler(b, fetch, lambda: False, pace_s=0, sleep=lambda s: None)
    assert f.fill("NEWUSDT") == "ok" and calls == ["1h", "4h"]
    calls.clear()
    assert f.fill("NEWUSDT") == "ok" and calls == []
    assert last == b.info[("NEWUSDT", "1h")]["last"]


def _full_fetch(now):
    def fetch(sym, iv, limit, start):
        step = K.STEP[iv]
        last = K.last_closed_start(now[0], step)
        first = start if start is not None else last - (limit - 2) * step
        return [_row(t) for t in range(first, last + 2 * step, step)][:limit]
    return fetch


def test_middle_hole_is_refilled():
    """저장 실패로 중간 한 봉이 빠진 뒤 다음 봉이 들어와도, 메우기가 그 구멍을 찾아 채운다(4시간봉도)."""
    now = [T0 + 600 * H1 + 5]
    b = _book(now)
    f = M.Filler(b, _full_fetch(now), lambda: False, pace_s=0, sleep=lambda s: None)
    assert f.fill("ABCUSDT") == "ok"
    t1, t2 = now[0] - now[0] % H1, now[0] - now[0] % H1 + H1
    now[0] = t2 + H1 + 5
    b.store.fail = True
    b.add_ws("ABCUSDT", "1h", {"t": t1, "o": 1, "h": 1.2, "l": 0.8, "c": 1.1, "v": 3})
    b.store.fail = False
    b.add_ws("ABCUSDT", "1h", {"t": t2, "o": 1, "h": 1.2, "l": 0.8, "c": 1.1, "v": 3})
    assert b.behind("ABCUSDT", "1h") == t1
    assert f.fill("ABCUSDT") == "ok" and b.behind("ABCUSDT", "1h") is None
    assert t1 in {x["t"] for x in K.unpack(b.store.d[("ABCUSDT", "1h")])}


def test_read_failure_does_not_overwrite():
    now = [T0 + 600 * H1 + 5]
    b = _book(now)
    f = M.Filler(b, _full_fetch(now), lambda: False, pace_s=0, sleep=lambda s: None)
    assert f.fill("ABCUSDT") == "ok"
    n = len(K.unpack(b.store.d[("ABCUSDT", "1h")]))
    b.store.load = lambda *a: (_ for _ in ()).throw(RuntimeError("read down"))
    assert b.add_ws("ABCUSDT", "1h", {"t": K.last_closed_start(now[0], H1) + H1, "o": 1, "h": 1.2, "l": 0.8, "c": 1.1, "v": 3}) is None
    assert len(K.unpack(b.store.d[("ABCUSDT", "1h")])) == n and b.stat["load_fail"] >= 1


def test_long_gap_rebuilds_all_4h_groups():
    """1시간봉을 한꺼번에 받으면 그 안의 완결된 4시간 묶음이 모두 생긴다(마지막 둘만이 아니라)."""
    now = [T0 + 48 * H1 + 5]
    b = _book(now)
    b.add("ABCUSDT", "1h", [{"t": T0 + k * H1, "o": 1, "h": 1.2, "l": 0.8, "c": 1.1, "v": 1} for k in range(48)], "rest")
    assert [x["t"] for x in K.unpack(b.store.d[("ABCUSDT", "4h")])] == [T0 + k * H4 for k in range(12)]


def test_exchange_gap_accepted_not_refetched_forever():
    now = [T0 + 600 * H1 + 5]
    b = _book(now)
    last = K.last_closed_start(now[0], H1)
    gap = last - 10 * H1
    calls = []

    def fetch(sym, iv, limit, start):
        calls.append((iv, start))
        rows = _full_fetch(now)(sym, iv, limit, start)
        return [r for r in rows if not (iv == "1h" and r[0] == gap)]          # 거래소에도 이 봉이 없음

    f = M.Filler(b, fetch, lambda: False, pace_s=0, sleep=lambda s: None)
    assert f.fill("ABCUSDT") == "ok"
    calls.clear()
    assert f.fill("ABCUSDT") == "ok" and calls == []
    assert f.stat["accepted_gaps"] == 1


def test_save_failure_during_fill_is_not_accepted_as_exchange_gap():
    now = [T0 + 600 * H1 + 5]
    b = _book(now)
    f = M.Filler(b, _full_fetch(now), lambda: False, pace_s=0, sleep=lambda s: None)
    assert f.fill("ABCUSDT") == "ok"
    t1 = now[0] - now[0] % H1
    now[0] = t1 + 2 * H1 + 5
    b.add_ws("ABCUSDT", "1h", {"t": t1 + H1, "o": 1, "h": 1.2, "l": 0.8, "c": 1.1, "v": 3})   # t1 빠짐
    b.store.fail = True
    assert f.fill("ABCUSDT") == "fail" and f.stat["accepted_gaps"] == 0
    b.store.fail = False
    assert f.fill("ABCUSDT") == "ok" and b.behind("ABCUSDT", "1h") is None


def test_two_missing_one_on_exchange():
    """연속 두 봉이 비었는데 첫 봉만 거래소에도 없음 → 첫 봉은 받아들이고 둘째 봉은 채운다."""
    now = [T0 + 600 * H1 + 5]
    b = _book(now)
    last = K.last_closed_start(now[0], H1)
    g1, g2 = last - 10 * H1, last - 9 * H1

    def fetch(sym, iv, limit, start):
        rows = _full_fetch(now)(sym, iv, limit, start)
        return [r for r in rows if not (iv == "1h" and r[0] == g1)]

    full = _full_fetch(now)
    b.add("ABCUSDT", "1h", [x for x in K.rest_rows(full("ABCUSDT", "1h", 499, None)) if x["t"] not in (g1, g2)], "rest")
    b.add("ABCUSDT", "4h", K.rest_rows(full("ABCUSDT", "4h", 300, None)), "rest")
    f = M.Filler(b, fetch, lambda: False, pace_s=0, sleep=lambda s: None)
    assert f.fill("ABCUSDT") == "ok"
    ts = {x["t"] for x in K.unpack(b.store.d[("ABCUSDT", "1h")])}
    assert g2 in ts and g1 not in ts and b.behind("ABCUSDT", "1h") is None


def test_first_hole_skip():
    bars = [{"t": T0}, {"t": T0 + 4 * H1}]
    assert K.first_hole(bars, H1) == T0 + H1
    assert K.first_hole(bars, H1, {T0 + H1}) == T0 + 2 * H1
    assert K.first_hole(bars, H1, {T0 + H1, T0 + 2 * H1, T0 + 3 * H1}) is None


def test_very_old_gap_replaced_and_others_continue():
    """Gemini: 499봉보다 오래 끊긴 종목은 끝 499봉으로 통째로 바뀌고(옛 봉 버림), 한 종목 실패가 다른 종목 메우기를 막지 않는다."""
    now = [T0 + 2000 * H1 + 5]
    b = _book(now)
    b.add("OLDUSDT", "1h", [{"t": T0 + k * H1, "o": 1, "h": 1.2, "l": 0.8, "c": 1.1, "v": 1} for k in range(400)], "rest")
    f = M.Filler(b, _full_fetch(now), lambda: False, pace_s=0, sleep=lambda s: None)
    assert f.fill("OLDUSDT") == "ok"
    bars = K.unpack(b.store.d[("OLDUSDT", "1h")])
    assert bars[0]["t"] > T0 + 400 * H1 and K.first_hole(bars, H1) is None and b.behind("OLDUSDT", "1h") is None


def test_fill_all_continues_after_one_symbol_fails(monkeypatch):
    svc = M.Service.__new__(M.Service)
    now = [T0 + 600 * H1 + 5]
    svc.book = _book(now)
    seen = []

    class F:
        ivs = ("1h", "4h")

        def fill(self, sym):
            seen.append(sym)
            return "fail" if sym == "AUSDT" else "ok"
    svc.filler = F()
    svc.universe = ["AUSDT", "BUSDT", "CUSDT"]
    svc._tick = lambda: True
    st = svc.fill_all()
    assert seen == ["AUSDT", "BUSDT", "CUSDT"] and st["failed"] == 1 and st["filled"] == 2 and st["stopped"] is None


def test_15m_subscribe_and_fill():
    """15분봉도 구독·저장·메우기 (사장님 12/16 「15분봉은 추가해줘」)."""
    ms = K.sub_messages(["AUSDT", "BUSDT"], ivs=K.STREAM_IVS)
    assert ms[0]["params"] == ["ausdt@kline_15m", "ausdt@kline_1h", "busdt@kline_15m", "busdt@kline_1h"]
    k = {"t": T0, "s": "AUSDT", "i": "15m", "o": "1", "h": "2", "l": "0.5", "c": "1.5", "v": "9", "x": True}
    assert K.parse_event({"data": {"e": "kline", "s": "AUSDT", "k": k}})[1] == "15m"
    now = [T0 + 600 * H1 + 5]
    b = _book(now)
    f = M.Filler(b, _full_fetch(now), lambda: False, pace_s=0, sleep=lambda s: None)
    f.ivs = ("15m", "1h", "4h")
    assert f.fill("AUSDT") == "ok"
    assert all(b.behind("AUSDT", iv) is None for iv in f.ivs)
    assert len(K.unpack(b.store.d[("AUSDT", "15m")])) == 498          # 499 받음 − 진행 중 봉 1


def test_shard_respects_stream_cap_with_two_intervals():
    syms = [f"S{i}USDT" for i in range(518)]
    per = K.MAX_STREAMS_PER_CONN // len(K.STREAM_IVS)
    groups = K.shard(syms, per)
    assert len(groups) == 3 and all(len(g) * len(K.STREAM_IVS) <= K.MAX_STREAMS_PER_CONN for g in groups)


def test_4h_volume_correction_propagates():
    now = [T0 + 8 * H1 + 5]
    b = _book(now)
    b.add("AUSDT", "1h", [{"t": T0 + k * H1, "o": 1, "h": 1.2, "l": 0.8, "c": 1.1, "v": 1} for k in range(8)], "rest")
    b.add("AUSDT", "1h", [{"t": T0 + H1, "o": 1, "h": 1.2, "l": 0.8, "c": 1.1, "v": 5}], "rest")     # 거래량만 정정
    assert K.unpack(b.store.d[("AUSDT", "4h")])[0]["v"] == 8.0


def test_replace_save_failure_keeps_real_store_state():
    now = [T0 + 2000 * H1 + 5]
    b = _book(now)
    b.add("OLDUSDT", "1h", [{"t": T0 + k * H1, "o": 1, "h": 1.2, "l": 0.8, "c": 1.1, "v": 1} for k in range(400)], "rest")
    before = b.store.d[("OLDUSDT", "1h")]
    b.store.fail = True
    new = [{"t": T0 + (1500 + k) * H1, "o": 1, "h": 1.2, "l": 0.8, "c": 1.1, "v": 1} for k in range(499)]
    b.add("OLDUSDT", "1h", new, "rest", replace=True)
    assert b.store.d[("OLDUSDT", "1h")] == before
    assert b.info[("OLDUSDT", "1h")]["n"] == 400 and b.info[("OLDUSDT", "1h")]["last"] == T0 + 399 * H1


def test_ivs_change_stops_fill_and_switches(monkeypatch):
    svc = M.Service.__new__(M.Service)
    svc.book = _book([T0 + 600 * H1])
    svc.filler = M.Filler(svc.book, lambda *a: [], lambda: False, pace_s=0, sleep=lambda s: None)
    svc.filler.ivs = ("15m", "1h", "4h")
    svc.stream_ivs, svc.universe, svc.conns = K.STREAM_IVS, [], []
    svc._mode_at = svc._health_at = svc._ivs_at = 0.0
    svc._off = False
    svc.fill_wanted = M.threading.Event()
    monkeypatch.setattr(M.Service, "_mode", staticmethod(lambda: "on"))
    monkeypatch.setattr(M.Service, "_setting", staticmethod(lambda k, d: "0"))
    monkeypatch.setattr(M.Service, "health", lambda self: {})
    assert svc._tick() is False and svc.stream_ivs == ("1h",) and svc.filler.ivs == ("1h", "4h") and svc.fill_wanted.is_set()


def test_tiny_4h_volume_correction_propagates_and_is_stable():
    now = [T0 + 8 * H1 + 5]
    b = _book(now)
    b.add("AUSDT", "1h", [{"t": T0 + k * H1, "o": 1, "h": 1.2, "l": 0.8, "c": 1.1, "v": 25} for k in range(8)], "rest")
    b.add("AUSDT", "1h", [{"t": T0 + H1, "o": 1, "h": 1.2, "l": 0.8, "c": 1.1, "v": 25.00005}], "rest")
    assert K.unpack(b.store.d[("AUSDT", "4h")])[0]["v"] == 100.00005
    saves = []
    b.store.save = lambda *a: saves.append(a)
    b.add("AUSDT", "1h", [], "rest")
    assert saves == []                                                    # 같은 1시간봉 → 다시 쓰지 않음


def test_filler_stops_mid_symbol_when_told():
    now = [T0 + 600 * H1 + 5]
    b = _book(now)
    calls = []
    f = M.Filler(b, lambda *a: calls.append(a) or [], lambda: False, pace_s=0, sleep=lambda s: None)
    f.keep_going = lambda: False
    assert f.fill("AUSDT") == "stop" and calls == []


def test_empty_response_for_hole_is_accepted_not_retried():
    """Gemini: 구멍 자리를 달라고 했는데 거래소가 빈 응답 → 그 시각을 받아들이고 다음 회차에 다시 요청하지 않는다."""
    now = [T0 + 600 * H1 + 5]
    b = _book(now)
    full = _full_fetch(now)
    last = K.last_closed_start(now[0], H1)
    gap = last - 5 * H1
    b.add("AUSDT", "1h", [x for x in K.rest_rows(full("AUSDT", "1h", 499, None)) if x["t"] != gap], "rest")
    b.add("AUSDT", "4h", K.rest_rows(full("AUSDT", "4h", 300, None)), "rest")
    calls = []

    def fetch(sym, iv, limit, start):
        calls.append(start)
        return [] if start == gap else full(sym, iv, limit, start)

    f = M.Filler(b, fetch, lambda: False, pace_s=0, sleep=lambda s: None)
    assert f.fill("AUSDT") == "ok" and f.stat["accepted_gaps"] == 1
    calls.clear()
    assert f.fill("AUSDT") == "ok" and calls == []


def test_off_stays_off_when_setting_unreadable(monkeypatch):
    """Gemini: 꺼진 동안 설정 읽기가 실패해도("keep") 저절로 켜지지 않는다."""
    svc = M.Service.__new__(M.Service)
    svc._off, svc._mode_at = True, 0.0
    calls = {"n": 0}

    def fake_mode():
        calls["n"] += 1
        if calls["n"] > 2:
            raise SystemExit
        return "keep"
    monkeypatch.setattr(M.Service, "_mode", staticmethod(fake_mode))
    monkeypatch.setattr(M.Service, "health", lambda self: {})
    monkeypatch.setattr(M.time, "sleep", lambda s: None)
    import pytest
    with pytest.raises(SystemExit):
        svc.loop()
    assert svc._off is True
