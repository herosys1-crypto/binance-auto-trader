"""Fix 563 — 그림자 워커 봉 출처(공용 봉 저장소 먼저, 모자라면 REST)."""
import random

from app.services import scan_bars as SB
from app.services import ws_klines as K
from app.workers import btc_weak_short_worker as BW
from app.workers import market_kline_stream as M

H1, H4 = K.H1, K.H4
T0 = 20800 * 86_400_000


def _raw(t, o=1.0, h=1.2, l=0.8, c=1.1, v=10.0):
    return [t, str(o), str(h), str(l), str(c), str(v), t + 1, "0", 1, "0", "0", "0"]


class Store:
    def __init__(self, d=None, boom=False):
        self.d, self.boom = d or {}, boom

    def load(self, sym, iv):
        if self.boom:
            raise RuntimeError("down")
        return self.d.get((sym, iv))


def _series(n, step, end_t, rnd=None):
    rnd = rnd or random.Random(1)
    out = []
    for k in range(n):
        o = rnd.uniform(1, 2)
        c = rnd.uniform(1, 2)
        out.append(_raw(end_t - (n - 1 - k) * step, o, max(o, c) * 1.05, min(o, c) * 0.95, c, rnd.uniform(1, 100)))
    return out


def _setup(n_closed=400, step=H4, iv="4h", fires_on=frozenset(), store_rows=None, syms=("AUSDT", "BUSDT", "CUSDT")):
    now = T0 + 500 * step + 60_000                      # 진행 중 봉 시작 1분 뒤
    live_t = K.last_closed_start(now, step) + step
    rest = {s: _series(n_closed, step, live_t, random.Random(hash(s) % 1000)) for s in syms}   # 끝 = 진행 중 봉
    calls = []

    def fetch(sym, i, limit, start):
        calls.append(sym)
        return rest[sym][-limit:]
    st = {}
    for s in syms:
        done, _ = SB.rest_bars(rest[s], step, now)
        st[(s, iv)] = K.pack(done if store_rows is None else store_rows(s, done))
    return now, rest, fetch, calls, Store(st)


def test_rest_bars_same_as_worker_bars():
    rows = _series(50, H4, T0 + 60 * H4) + [["x"]]
    now = T0 + 60 * H4 + 5
    assert SB.rest_bars(rows, H4, now) == BW._bars(rows, H4, now)


def test_store_prefix_matches_stream_mainnet():
    assert SB.STORE_PREFIX == M.PREFIX[False]


def test_no_signal_no_rest_call():
    now, rest, fetch, calls, store = _setup()
    src = SB.Source("ws", fetch, now, "t", store, compare_n=0)
    done, live, used = src.window("AUSDT", "4h", 301, fires=lambda d: False)
    assert calls == [] and live is None and used is False and len(done) == 300
    assert done == SB.rest_bars(rest["AUSDT"][-301:], H4, now)[0]


def test_signal_uses_rest_bars_and_live_open():
    now, rest, fetch, calls, store = _setup()
    src = SB.Source("ws", fetch, now, "t", store, compare_n=0)
    done, live, used = src.window("AUSDT", "4h", 301, fires=lambda d: True)
    exp_done, exp_live = SB.rest_bars(rest["AUSDT"][-301:], H4, now)
    assert calls == ["AUSDT"] and used and done == exp_done and live == exp_live and live is not None
    assert src.stat["sig_diff"] == 0


def test_stale_store_falls_back_to_rest():
    now, rest, fetch, calls, store = _setup(store_rows=lambda s, d: d[:-1])        # 최신 마감 봉 없음
    src = SB.Source("ws", fetch, now, "t", store, compare_n=0)
    done, live, used = src.window("AUSDT", "4h", 301, fires=lambda d: False)
    assert calls == ["AUSDT"] and used and live is not None and src.stat["fallback"] == 1


def test_gap_or_short_store_falls_back():
    def gap(s, d):
        return d[:100] + d[101:]
    now, rest, fetch, calls, store = _setup(store_rows=gap)
    src = SB.Source("ws", fetch, now, "t", store, compare_n=0)
    src.window("AUSDT", "4h", 301, fires=lambda d: False)
    now, rest, fetch, calls2, store = _setup(n_closed=120)
    src2 = SB.Source("ws", fetch, now, "t", store, compare_n=0)
    src2.window("AUSDT", "4h", 301, fires=lambda d: False)
    assert calls == ["AUSDT"] and calls2 == ["AUSDT"]


def test_store_read_error_falls_back():
    now, rest, fetch, calls, _ = _setup()
    src = SB.Source("ws", fetch, now, "t", Store(boom=True), compare_n=0)
    _, live, used = src.window("AUSDT", "4h", 301, fires=lambda d: False)
    assert used and live is not None and src.stat["fallback"] == 1


def test_rest_mode_is_old_behaviour():
    now, rest, fetch, calls, store = _setup()
    src = SB.Source("rest", fetch, now, "t", store)
    src.pick(["AUSDT", "BUSDT"])
    for s in ("AUSDT", "BUSDT"):
        done, live, used = src.window(s, "4h", 301, fires=lambda d: False)
        assert used and (done, live) == SB.rest_bars(rest[s][-301:], H4, now)
    assert calls == ["AUSDT", "BUSDT"] and src.sample == set()


def test_sample_compares_and_counts_differences():
    def bad(s, d):
        d = [dict(x) for x in d]
        if s == "BUSDT":
            d[-1]["c"] = d[-1]["c"] * 1.01
        return d
    now, rest, fetch, calls, store = _setup(store_rows=bad)
    src = SB.Source("ws", fetch, now, "t", store, compare_n=3)
    src.pick(["AUSDT", "BUSDT", "CUSDT"])
    for s in ("AUSDT", "BUSDT", "CUSDT"):
        _, live, _ = src.window(s, "4h", 301, fires=lambda d: False)
        assert live is not None                           # 비교 종목은 REST 봉으로 진행
    assert src.stat["sampled"] == 3 and src.stat["bar_diff"] == 1 and src.stat["diff_syms"] == ["BUSDT:4h:bar"]


def test_store_signal_but_rest_not_follows_rest():
    now, rest, fetch, calls, store = _setup()
    marker = {"n": 0}

    def fires(d):
        marker["n"] += 1
        return marker["n"] == 1                           # 저장소 봉에선 신호, REST 봉에선 아님
    src = SB.Source("ws", fetch, now, "t", store, compare_n=0)
    done, live, used = src.window("AUSDT", "4h", 301, fires=fires)
    assert used and live is not None and src.stat["sig_diff"] == 1


def test_btc_context_without_fires():
    now, rest, fetch, calls, store = _setup(syms=("BTCUSDT",))
    src = SB.Source("ws", fetch, now, "t", store, compare_n=0)
    done, live, used = src.window("BTCUSDT", "4h", 301)
    assert calls == [] and len(done) == 300 and live is None


def test_compare_n_clamped_and_sample_deterministic():
    src = SB.Source("ws", lambda *a: [], T0, "t", Store(), compare_n=10_000)
    assert src.compare_n == 200
    a = SB.Source("ws", lambda *a: [], T0, "t", Store(), compare_n=5)
    b = SB.Source("ws", lambda *a: [], T0, "t", Store(), compare_n=5)
    syms = [f"S{i}USDT" for i in range(100)]
    a.pick(syms)
    b.pick(syms)
    assert a.sample == b.sample and len(a.sample) == 5


def test_no_store_means_rest():
    src = SB.Source("ws", lambda *a: [], T0, "t", None)
    assert src.mode == "rest"


# ── 워커 통합 (Fix 560 vsw 시험 환경 재사용) ──
import pytest  # noqa: E402

import tests.test_fix560_vsw_shadow as T560  # noqa: E402
from tests.test_fix560_vsw_shadow import env  # noqa: E402,F401 — 픽스처


def _fill_store(env, monkeypatch, syms, tweak=None):
    from app.services.kline_store import RedisKlineStore
    kv = {}

    class FR:
        def setex(self, k, ttl, v): kv[k] = v; env["redis"][k] = v

        def get(self, k): return kv.get(k)

        def pipeline(self): raise RuntimeError("no pipeline")        # flush 실패는 조용히
    monkeypatch.setattr("app.core.redis_client.get_redis_client", lambda: FR())
    st = RedisKlineStore("ws", frozenset({"4h"}), client=lambda: FR())
    for sym in syms:
        done = [dict(b) for b in env["k"][(sym, "4h")] if b["t"] + H4 <= T560.NOW]
        if tweak:
            done = tweak(sym, done)
        st.save(sym, "4h", K.pack(done))


@pytest.fixture()
def long_env(env):
    for sym in ("XUSDT", "YUSDT"):
        env["k"][(sym, "4h")] = T560._flat(400) + [{"t": T560.T0 + H4, "o": 1.1, "h": 1.1, "l": 1.1, "c": 1.1, "v": 1.0}]
    T560._spike(env["k"][("XUSDT", "4h")], 399)
    return env


def test_vsw_ws_only_signal_symbol_hits_rest_and_same_row(long_env, monkeypatch):
    env = long_env
    env["set"]["scan_compare_n"] = "0"
    _fill_store(env, monkeypatch, ["XUSDT", "YUSDT"])
    r = env["WK"].run_vsw_short_once()
    k4 = [c for c in env["calls"] if c[1] == "4h"]
    assert k4 == [("XUSDT", "4h", 301)]                                   # YUSDT 는 저장소만
    assert r["opened"] == 1 and r["src"]["store"] == 2 and r["src"]["rest"] == 1 and r["src"]["sig_diff"] == 0
    ws_rows = env["rows"]()
    # 같은 자료로 rest 모드 → 같은 행
    with env["Session"](env["eng"]) as db:
        db.query(env["Row"]).delete()
        db.commit()
    env["set"]["scan_source"] = "rest"
    env["calls"].clear()
    r2 = env["WK"].run_vsw_short_once()
    assert r2["src"]["src"] == "rest" and [c for c in env["calls"] if c[1] == "4h"] == [("XUSDT", "4h", 301), ("YUSDT", "4h", 301)]
    assert env["rows"]() == ws_rows


def test_vsw_stale_store_falls_back_and_still_opens(long_env, monkeypatch):
    env = long_env
    env["set"]["scan_compare_n"] = "0"
    _fill_store(env, monkeypatch, ["XUSDT", "YUSDT"], tweak=lambda s, d: d[:-1])
    r = env["WK"].run_vsw_short_once()
    assert r["opened"] == 1 and r["src"]["fallback"] == 2


def test_all_four_workers_use_source():
    import inspect
    from app.workers import btc_weak_short_worker, vsh_short_worker, vsw_short_worker, xds_short_worker
    for m, name in ((vsw_short_worker, "vsw"), (vsh_short_worker, "vsh"), (xds_short_worker, "xds"), (btc_weak_short_worker, "btcweak")):
        src = inspect.getsource(m._scan)
        assert f'SB.Source.from_db(db, fetch, now, "{name}")' in src and "src.window(" in src and 'stat["src"] = src.flush()' in src
        assert "_bars(fetch(sym," not in src                               # 종목 루프에 직접 REST 가 남지 않음
