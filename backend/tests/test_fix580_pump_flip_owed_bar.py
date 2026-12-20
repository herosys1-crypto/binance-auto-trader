"""Fix 580: 묵은 회차에 청산된 종목의 무장(3일)이 이미 끝났어도, 밀린 마감 봉은 다음 회차가 판정한다.

마감 경계에 청산된 회차에 마감 봉 응답이 묵으면 상태는 IDLE 인데 그 봉은 아직 판정 전이다. 무장이 살아 있으면 다음 회차가 보지만,
끝났으면 종목 고르기에서 빠져 그 봉의 새 신호를 영영 놓쳤다(자료가 제때 왔으면 같은 회차에 판정했을 봉).
"""
import json

import pytest

from app.services import pump_flip as PF
from app.workers import pump_flip_tf_worker as T
from app.workers import pump_flip_worker as W

M15, H4 = W.M15, W.H4
CLOSE = 1_760_000_000_000 // H4 * H4                       # 청산 = 이 4H 마감 경계
NAMES = ["4h", "4hx", "1h"]


def w_tf(name): return H4 if name == "4h" else T.FAMS[name].tf_ms


class World:
    """보유 중인 종목 하나(무장 없음). CLOSE 직전 15분봉에서 익절. stale_until 전에는 마감 봉 응답에 마지막 봉이 없다."""

    def __init__(self, monkeypatch, name, stale_until, entry_age=10 * 86_400_000 - M15):
        import app.integrations.binance.client as C
        self.name, self.now, self.judged, self.calls, self.stale_until = name, CLOSE + 60_000, [], [], stale_until
        self.frozen, self.lows = False, {}
        self.lag, self.turn = 0, False                     # 회차가 종목을 고른 때부터 이 종목 차례까지 걸린 시간(앞 종목들의 요청)
        self.gap, self.listed = 0, False                   # 무장 목록을 읽고 무장 끝을 읽기까지 걸린 시간
        self.exit_t = CLOSE - M15                          # 익절선을 찍는 15분봉
        if name == "4h":
            from tests.test_fix506_507_pump_flip_watch_retry import _env
            self.r, self.tf, self.key, self.cur = _env(monkeypatch, self.now, [], []), H4, "pumpflip", "last4"
        else:
            from tests.test_fix509_pump_flip_tf import _env
            (self.r, _rec), self.tf, self.key, self.cur = _env(monkeypatch, self.now, {}, []), T.FAMS[name].tf_ms, f"pumpflip{name}", "lastb"
        monkeypatch.setattr(W, "_now_ms", lambda: self.now + (self.lag if self.turn else self.gap if self.listed else 0))
        get, scan = self.r.get, self.r.scan_iter

        def get_(k):                                       # 상태를 다 읽었으면 종목을 도는 중
            self.turn = self.turn or k == f"{self.key}:state:XUSDT"
            return get(k)

        def scan_(pat):
            keys = list(scan(pat))
            self.listed = self.listed or ":arm:" in pat
            return keys
        monkeypatch.setattr(self.r, "get", get_)
        monkeypatch.setattr(self.r, "scan_iter", scan_)
        monkeypatch.setattr(C.BinanceClient, "get_24hr_ticker", lambda self, symbol=None: [])
        monkeypatch.setattr(C.BinanceClient, "get_klines", lambda _s, symbol, interval, limit, start_time=None: self.klines(symbol, interval, start_time))

        def judge(state, b, p, tf_ms=H4):                  # 판정 = 「비보유로 본 마감 봉」을 적는다(진짜 신호 대신)
            if state.get("mode") == "IDLE":
                self.judged.append(b[-1]["t"])
            return dict(state), []
        monkeypatch.setattr(PF, "on_4h_close", judge)
        self.put({"mode": "SHORT", "entry": 1.0, "entry_t": CLOSE - entry_age, "sl": 1.2, "tp": 0.9, "sig_t": CLOSE - entry_age - H4,
                  "last_sig_t": CLOSE - entry_age - H4, self.cur: CLOSE - 2 * self.tf, "last15": CLOSE - 2 * M15})

    def put(self, st): self.r.set(f"{self.key}:state:XUSDT", json.dumps(st))
    def state(self): return json.loads(self.r.get(f"{self.key}:state:XUSDT"))

    def klines(self, sym, iv, start):
        self.calls.append((sym, iv))
        ms = {"15m": M15, "4h": H4, "1h": T.H1}[iv]
        last = self.now // ms * ms - ms
        if iv != "15m" and self.now < self.stale_until:
            last = min(last, CLOSE - 2 * ms) if self.frozen else last - ms     # 멈춤 = CLOSE 에 마감한 봉부터 안 옴 · 아니면 늘 한 봉 늦음
        out = []
        end = last + 2 * ms                                         # 실제 응답처럼 그때 만들어지던 봉까지(묵은 응답이면 덜 찬 마지막 봉 · Fix 582)
        for t in range(last - (399 if iv == "15m" else 99) * ms, end, ms):
            lo = self.lows.get(t, 0.8 if t == self.exit_t else 0.995) if iv == "15m" else 0.995
            if start is None or t >= start:
                out.append([t, 1.0, 1.005, lo, 1.0, 0, t + ms - 1, 0])
        return out

    def arm(self, end, mp):                                # 무장 남은 시간 = 실제 Redis 처럼 읽는 순간 기준(ttl 은 초로 반올림)
        key = "pumpflip1h:arm:XUSDT" if self.name == "1h" else "pumpflip:arm:XUSDT"

        def left(k):
            assert k == key
            return end - W._now_ms() if W._now_ms() < end else -2
        mp.setattr(self.r, "pttl", left, raising=False)
        mp.setattr(self.r, "ttl", lambda k: (left(k) + 500) // 1000 if left(k) > 0 else -2, raising=False)

        def sync(now):
            self.r.delete(key)
            if now < end:
                self.r.setex(key, (end - now) // 1000 + 1, "1")
        return sync

    def cycle(self, now, retry=False):
        self.now, self.calls, self.turn, self.listed = now, [], False, False
        return W.run_pump_flip_once(retry=retry) if self.name == "4h" else T.run_family(self.name)


@pytest.mark.parametrize("name", NAMES)
def test_owed_bar_is_judged_after_arm_expired(monkeypatch, name):
    w = World(monkeypatch, name, stale_until=CLOSE + 5 * 60_000)
    w.cycle(CLOSE + 60_000)
    assert w.state()["mode"] == "IDLE" and w.judged == []          # 청산은 그 회차에, 봉은 아직
    w.cycle(CLOSE + 16 * 60_000)
    assert w.judged == [CLOSE - w.tf] and w.state()[w.cur] == CLOSE - w.tf
    for k in range(2, 40):                                          # 갚은 뒤에는 다시 감시하지 않는다(새 봉이 마감돼도 요청 0)
        w.cycle(CLOSE + k * M15 + 60_000)
        assert w.calls == []
    assert w.judged == [CLOSE - w.tf] and "owe" not in w.state()


@pytest.mark.parametrize("name", NAMES)
def test_fresh_cycle_same_as_before(monkeypatch, name):
    """정상 회차: 청산과 봉 판정이 한 회차에 끝나고 표시도, 다음 회차 요청도 없다."""
    w = World(monkeypatch, name, stale_until=0)
    w.cycle(CLOSE + 60_000)
    assert w.judged == [CLOSE - w.tf] and "owe" not in w.state()
    w.cycle(CLOSE + H4 + 60_000)
    assert w.calls == [] and w.judged == [CLOSE - w.tf]


def test_4h_retry_cycle_also_pays(monkeypatch):
    w = World(monkeypatch, "4h", stale_until=CLOSE + 3 * 60_000)
    w.cycle(CLOSE + 60_000)
    w.cycle(CLOSE + 4 * 60_000, retry=True)
    assert w.judged == [CLOSE - H4]


@pytest.mark.parametrize("name", NAMES)
def test_gives_up_after_arm_ttl(monkeypatch, name):
    """마감 봉이 끝내 안 오는 종목(상장 폐지 등)을 영원히 묻지 않는다 — 무장과 같은 3일."""
    w = World(monkeypatch, name, stale_until=1 << 60)
    w.frozen = True
    w.cycle(CLOSE + 60_000)
    assert w.state()["owe"] == CLOSE - w.tf
    for _ in range(2):                                              # 묻기만 하고 기한은 늘지 않는다
        w.cycle(CLOSE + W.ARM_TTL * 1000)
        assert w.calls != [] and w.state()["owe"] == CLOSE - w.tf
    w.cycle(CLOSE + W.ARM_TTL * 1000 + 1)
    assert w.calls == [] and w.judged == []


@pytest.mark.parametrize("name", NAMES)
def test_expired_idle_without_debt_is_still_ignored(monkeypatch, name):
    w = World(monkeypatch, name, stale_until=0)
    w.put({"mode": "IDLE", w.cur: CLOSE - 5 * w.tf, "last15": 0})
    w.cycle(CLOSE + 60_000)
    assert w.calls == [] and w.judged == []


def test_owed_and_settle_rules():
    now, bar = CLOSE + 60_000, CLOSE - H4

    def settle(before, after, watched, at=now, left=0):
        return W.settle_owed(before, after, watched, at + left * 1000 if left > 0 else 0, at, "last4", H4)
    idle = {"mode": "IDLE", "last4": bar - H4}
    assert settle({"mode": "SHORT"}, idle, False)["owe"] == bar                                  # 보유하다 청산
    assert settle(idle, idle, True)["owe"] == bar
    assert settle(idle, {**idle, "last4": bar}, True, left=3 * 3600)  == {**idle, "last4": bar}  # 다음 마감 전에 무장이 끝남 = 밀린 것 없음
    assert settle(idle, {**idle, "last4": bar}, True, left=9 * 3600)["owe"] == bar + 2 * H4      # 무장이 끝나기 전 마지막 마감 봉
    assert settle(idle, idle, True)["owe"] == bar and W.arm_end(type("R", (), {"pttl": lambda s, k: -2, "ttl": lambda s, k: -2})(), "x") == 0   # Redis: 키 없음
    assert "owe" not in settle(idle, idle, False)
    held = {"mode": "SHORT", "last4": bar - H4}                                                  # Fix 584: 보유 중엔 무장 끝을 읽은 회차만 적는다
    assert settle(held, held, True, left=9 * 3600)["owe"] == bar + 2 * H4
    assert "owe" not in settle(held, held, True) and "owe" not in settle(held, held, False)          # 1d(무장 없음)·끝을 못 읽은 회차는 안 적는다
    assert settle({**held, "owe": bar}, {"mode": "IDLE", "last4": bar - H4}, False, at=CLOSE - 1000)["owe"] == bar   # 목록에서 이미 빠짐
    old = {**idle, "owe": bar}
    assert settle(old, old, False, at=now + H4)["owe"] == bar                                    # 다음 봉으로 옮겨 가지 않는다
    assert "owe" not in settle(old, {**old, "last4": bar}, False, at=now + H4)                   # 갚으면 끝
    assert "owe" not in settle(old, {"mode": "WATCH", "owe": bar, "last4": 0}, False)
    assert W.owed(old, now, "last4", H4)
    for bad in ({}, idle, {**idle, "owe": None}, {**idle, "owe": "x"}, {**idle, "owe": [1]}, {**idle, "owe": float("inf")},
                {**idle, "owe": CLOSE}, {**old, "mode": "SHORT"}, {**old, "last4": bar}):
        assert not W.owed(bad, now, "last4", H4)


@pytest.mark.parametrize("name", NAMES)
def test_owed_bar_judged_even_if_next_bar_never_comes(monkeypatch, name):
    """밀린 봉은 왔는데 그다음 봉이 계속 없다(점검·거래 중단) — 온 봉은 판정하고, 그다음 봉은 묻지 않는다."""
    w = World(monkeypatch, name, stale_until=1 << 60)               # 늘 마지막 한 봉이 없는 응답
    w.cycle(CLOSE + 60_000)
    assert w.judged == []
    w.cycle(CLOSE + w.tf + 60_000)
    assert w.judged == [CLOSE - w.tf] and "owe" not in w.state()
    w.cycle(CLOSE + w.tf + 16 * 60_000)
    assert w.calls == []


def _entry_judge(want):
    """want 봉에서만 진입하는 판정."""
    def judge(state, b, p, tf_ms=H4):
        x = b[-1]
        if state.get("mode", "IDLE") != "IDLE" or x["t"] != want:
            return dict(state), []
        s = {"mode": "SHORT", "entry": 1.0, "entry_t": x["t"] + tf_ms, "sl": 1.2, "tp": 0.5, "sig_t": x["t"], "last_sig_t": x["t"]}
        return s, [{"type": "open", "side": "SHORT", "price": 1.0, "t": s["entry_t"], "sl": 1.2, "tp": 0.5, "sig_t": x["t"]}]
    return judge


# (늦게 온 정도, 진입 신호 봉, 첫 커서, 15분봉 상황) → 실주문한 진입 시각
@pytest.mark.parametrize("case, rounds_late, want, cur0, bad15, orders", [
    ("밀린 봉 진입을 30분 안에 갚음", 1, CLOSE - H4, False, None, [CLOSE]),
    ("두 봉 늦게 옴 — 감시 끝난 뒤 봉의 진입은 없음", 32, CLOSE + H4, False, None, []),
    ("처음 본 종목(커서 0)도 같다", 32, CLOSE + H4, True, None, []),
    ("커서 0 · 밀린 봉 진입", 1, CLOSE - H4, True, None, [CLOSE]),
    ("진입 뒤 15분봉에서 이미 익절", 1, CLOSE - H4, False, "exit", []),
    ("진입 뒤 15분봉 요청 실패", 1, CLOSE - H4, False, "error", []),
    ("진입 뒤 15분봉이 조용히 묵음", 1, CLOSE - H4, False, "stale", []),
])
def test_4hx_live_orders(monkeypatch, case, rounds_late, want, cur0, bad15, orders):
    from app.services import pump_flip_live as L
    opened = []
    w = World(monkeypatch, "4hx", stale_until=CLOSE + (rounds_late - 1) * M15 + 5 * 60_000)
    monkeypatch.setattr(W, "_setting", lambda db, k, d: "on" if k == "pumpflip4hx_mode" else d)
    monkeypatch.setattr(L, "live_params", lambda db, fam=L.FAM_4H: {"ok": fam.key == "pumpflip4hx", "why": ""})
    monkeypatch.setattr(W, "_last_price", lambda bc, sym: 1.0)
    monkeypatch.setattr(L, "open_live", lambda db, sym, e, live, price_now=None, fam=None: opened.append(e["t"]) or (True, "#1"))
    if cur0:
        w.put({"mode": "IDLE"})
        w.r.setex("pumpflip:arm:XUSDT", 300, "1")
    w.cycle(CLOSE + 60_000)
    w.r.delete("pumpflip:arm:XUSDT")
    monkeypatch.setattr(PF, "on_4h_close", _entry_judge(want))
    if bad15 == "exit":
        w.lows[CLOSE] = 0.4
    elif bad15:
        plain = w.klines

        def klines(sym, iv, start):
            if iv == "15m" and bad15 == "error":
                raise RuntimeError("timeout")
            return [x for x in plain(sym, iv, start) if iv != "15m" or x[0] < CLOSE]
        w.klines = klines
    w.cycle(CLOSE + rounds_late * M15 + 60_000)
    assert opened == orders
    if want == CLOSE - H4:
        assert w.state()["mode"] == ("IDLE" if bad15 == "exit" else "SHORT")           # 주문과 별개로 그림자 진입은 남는다
        w.klines = w.__class__.klines.__get__(w)
        w.cycle(CLOSE + (rounds_late + 1) * M15 + 60_000)
        assert opened == orders                                                         # 다음 회차에 뒤늦게 쫓지 않는다


@pytest.mark.parametrize("name", NAMES)
def test_slow_round_does_not_shorten_the_arm(monkeypatch, name):
    """무장은 마감 1분 남짓 뒤에 끝나는 일이 잦다. 회차가 느려 이 종목 차례가 2분 늦어도 무장 끝을 이르게 보지 않는다(심판 3차 지적)."""
    w = World(monkeypatch, name, stale_until=0)
    w.put({"mode": "IDLE", w.cur: CLOSE - 2 * w.tf, "last15": 0})
    w.lag, sync = 120_000, w.arm(CLOSE + w.tf + 61_000, monkeypatch)
    for at in (CLOSE + 6 * 60_000, CLOSE + w.tf + 6 * 60_000):      # 장애·묵음 없음: 두 마감 봉 다 무장 중에 마감
        sync(at)
        w.cycle(at)
    assert w.judged == [CLOSE - w.tf, CLOSE] and "owe" not in w.state()


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("case", ["감시만 하던 종목", "앞 회차가 이미 본 종목", "그 회차에 청산된 종목"])
@pytest.mark.parametrize("end_off", [30_000, -10_000])
def test_arm_ending_during_a_late_round(monkeypatch, name, case, end_off):
    """Fix 583(심판 4차 지적): 늦은 회차가 마감 30초 전에 시작하고, 이 종목 차례(70초 뒤)가 오기 전에 무장이 끝나도 감시 중에 마감한 봉은 판정한다.
    마감 10초 전에 끝난 무장이면 그 봉은 보지 않는다."""
    w, close = World(monkeypatch, name, stale_until=0), CLOSE + w_tf(name)
    if case != "그 회차에 청산된 종목":
        w.put({"mode": "IDLE", w.cur: CLOSE - 2 * w.tf, "last15": 0})
    sync = w.arm(close + end_off, monkeypatch)
    for at, lag in [(CLOSE + 60_000, 0)] * (case == "앞 회차가 이미 본 종목") + [(close - 30_000, 70_000), (close + 16 * 60_000, 0)]:
        sync(at)
        w.lag = lag
        w.cycle(at)
    assert w.judged == [CLOSE - w.tf] + [CLOSE] * (end_off > 0) and "owe" not in w.state()
    w.cycle(close + w.tf + 60_000)                                  # 무장이 끝난 뒤의 봉은 보지 않는다
    assert w.calls == []


@pytest.mark.parametrize("name", NAMES)
def test_arm_gone_between_listing_and_reading_its_end(monkeypatch, name):
    """Fix 583(심판 지적): 마감 1초 전에 무장 목록을 읽고 2초 뒤 무장 끝을 읽었는데 그 사이 마감하고 무장도 끝났다 — 앞 회차가 적어 둔 봉을 지우지 않는다."""
    close = CLOSE + w_tf(name)
    w = World(monkeypatch, name, stale_until=close)                # 응답이 묵어 앞 회차가 본 게 없다 — 4hx·1h 도 그 회차에 이 종목을 다시 본다
    w.frozen = True
    w.put({"mode": "IDLE", w.cur: CLOSE - 2 * w.tf, "last15": 0})
    sync = w.arm(close + 500, monkeypatch)
    for at, gap in [(CLOSE + 60_000, 0), (close - 1_000, 2_000), (close + 60_000, 0)]:
        sync(at)
        w.gap = gap
        w.cycle(at)
    assert w.judged == [CLOSE - w.tf, CLOSE] and "owe" not in w.state()


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("where", ["목록과 무장 끝 사이", "회차 시각과 목록 사이"])
@pytest.mark.parametrize("end_off", [500, -500])
@pytest.mark.parametrize("mode", ["SHORT", "WATCH"])
def test_exit_round_crossing_the_close_while_arm_ends(monkeypatch, name, where, end_off, mode):
    """Fix 584: 보유(대기)가 끝나는 회차가 마감 1초 전에 시작하고, 종목 고르기 도중 마감과 무장 끝이 함께 지나갔다 — 감시 중에 마감한 봉은 다음 회차가 본다.
    마감 0.5초 전에 끝난 무장이면 그 봉은 보지 않는다(감시가 끝난 뒤의 봉)."""
    close = CLOSE + w_tf(name)
    w = World(monkeypatch, name, stale_until=0)
    w.exit_t = close - 2 * M15                                      # 이 회차에야 보이는 마지막 15분봉에서 익절
    if mode == "WATCH":                                             # 대기가 끝남 = 상태 종목이 IDLE 이 되는 다른 길
        w.put({**w.state(), "mode": "WATCH", "hi7": 1.0, "bars": 1})
    sync = w.arm(close + end_off, monkeypatch)
    for s in (CLOSE + 60_000, CLOSE + 2 * 60_000):                  # 앞 회차(보유 중)
        sync(s)
        w.cycle(s)
    assert w.state()["mode"] == mode and w.judged == []
    if mode == "WATCH":
        real = w.process = (W if name == "4h" else T).process_symbol

        def ends_now(sym, st, *a, **k):
            return real(sym, {**st, "mode": "IDLE"}, *a, **k)
        monkeypatch.setattr(W if name == "4h" else T, "process_symbol", ends_now)
    sync(close - 1_000)
    if where == "목록과 무장 끝 사이":
        w.gap = 2_000
    else:
        scan = w.r.scan_iter

        def late_scan(pat):
            if ":arm:" in pat and w.now < close:
                w.now += 2_000
                sync(w.now)
            return scan(pat)
        monkeypatch.setattr(w.r, "scan_iter", late_scan)
    w.cycle(close - 1_000)
    assert w.state()["mode"] == "IDLE"
    w.gap = 0
    for k in (1, 16, 31):
        sync(close + k * 60_000)
        w.cycle(close + k * 60_000)
    assert w.judged == [CLOSE] * (end_off > 0) and "owe" not in w.state() and w.calls == []


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("off", [-300, -1, 0, 300])
def test_arm_end_is_not_rounded_to_seconds(monkeypatch, name, off):
    """Fix 583(심판 지적): 마감 0.3초 앞뒤에 끝나는 무장 — 초로 반올림하면 안 볼 봉을 보거나 볼 봉을 놓친다."""
    w, close = World(monkeypatch, name, stale_until=0), CLOSE + w_tf(name)
    w.put({"mode": "IDLE", w.cur: CLOSE - 2 * w.tf, "last15": 0})
    sync = w.arm(close + off, monkeypatch)
    for at in (CLOSE + 60_100, close + 60_000):
        sync(at)
        w.cycle(at)
    assert w.judged == [CLOSE - w.tf] + [CLOSE] * (off >= 0)


@pytest.mark.parametrize("end_off", [30_000, -10_000])              # 마감 전에 끝난 무장도 같다: 보유하던 종목은 늘 회차 시각까지 마감한 봉을 본다
@pytest.mark.parametrize("fail", [False, True])
@pytest.mark.parametrize("name", ["4h", "1h"])                      # 4hx 는 티커를 받지 않는다
def test_slow_ticker_across_the_close(monkeypatch, name, fail, end_off):
    """Fix 583(교차 감사 지적): 마감 30초 전에 시작한 회차가 티커에서 70초 걸리는 사이 무장이 끝났다. 그 회차에 청산된 종목도 그 봉을 본다."""
    import app.integrations.binance.client as C
    w, close = World(monkeypatch, name, stale_until=0), CLOSE + w_tf(name)
    sync = w.arm(close + end_off, monkeypatch)
    sync(close - 30_000)

    def ticker(self, symbol=None):
        if w.now < close:
            w.now += 70_000
            sync(w.now)
        if fail:
            raise TimeoutError()
        return []
    monkeypatch.setattr(C.BinanceClient, "get_24hr_ticker", ticker)
    for at in (close - 30_000, close + 16 * 60_000):
        w.cycle(at)
    assert w.judged == [CLOSE - w.tf, CLOSE] and "owe" not in w.state()


@pytest.mark.parametrize("ok15", [True, False])
def test_pay_owed_marks_opens_from_the_follow_up_too(ok15):
    """밀린 봉 = 신호만, 진입은 이어 본 다음 봉에서: 최신 15분봉까지 못 봤으면 그 진입도 실주문 대상이 아니다."""
    now = CLOSE + H4 + 20 * 60_000
    seen = now // M15 * M15 - (M15 if ok15 else 2 * M15)

    def run(st, t):
        if t == CLOSE:
            return {"mode": "WATCH", "last4": CLOSE - H4}, [{"type": "signal", "t": CLOSE - H4}]
        assert t == now and st["mode"] == "WATCH"
        return {"mode": "SHORT", "last4": CLOSE, "last15": seen}, [{"type": "open", "side": "SHORT", "t": CLOSE + H4}]
    _, evs = W.pay_owed(run, {"mode": "IDLE", "owe": CLOSE - H4}, now, H4)
    assert [e["type"] for e in evs] == ["signal", "open"] and evs[1].get("unchecked15", False) is (not ok15)


@pytest.mark.parametrize("name", NAMES)
def test_signal_on_owed_bar_survives_when_next_bar_is_late(monkeypatch, name):
    """심판 지적: 밀린 봉에서 신호가 났는데 그다음 봉이 아직이면 신호를 버리지 않는다."""
    w = World(monkeypatch, name, stale_until=1 << 60)
    w.cycle(CLOSE + 60_000)
    monkeypatch.setattr(PF, "on_4h_close", _entry_judge(CLOSE - w.tf))
    w.cycle(CLOSE + w.tf + 60_000)
    assert w.state()["mode"] == "SHORT" and w.state()["entry_t"] == CLOSE and w.state()[w.cur] >= CLOSE - w.tf


def test_non_coin_is_not_revived(monkeypatch):
    w = World(monkeypatch, "4h", stale_until=CLOSE + 5 * 60_000)
    w.cycle(CLOSE + 60_000)
    monkeypatch.setattr("app.services.pump_flip_live.non_coin_symbols", lambda db, syms: set(syms) & {"XUSDT"})
    w.cycle(CLOSE + 16 * 60_000)
    assert w.calls == [] and w.judged == []


def test_new_signal_on_owed_bar_is_recorded_with_real_judge(monkeypatch):
    """진짜 판정 함수로 끝까지: 밀린 봉이 정점 신호 봉이면 다음 회차에 신호가 나고 감시로 넘어간다."""
    from tests.test_pump_flip import pump_series
    real = PF.on_4h_close
    w = World(monkeypatch, "4h", stale_until=CLOSE + 5 * 60_000)
    monkeypatch.setattr(PF, "on_4h_close", real)
    w.put({**w.state(), "last_sig_t": CLOSE - 12 * 86_400_000})      # 신호 이틀 뒤 진입 — 재신호 제한 10일은 지났다
    bars = pump_series()
    shift = CLOSE - H4 - bars[-1]["t"]
    plain = w.klines

    def klines(sym, iv, start):
        if iv == "15m":
            return plain(sym, iv, start)
        w.calls.append((sym, iv))
        rows = [[b["t"] + shift, b["o"], b["h"], b["l"], b["c"], 0, 0, 0] for b in bars]
        return rows if w.now < w.stale_until else rows + [[CLOSE] + [bars[-1]["c"]] * 4 + [0, 0, 0]]     # 진행 중 봉이 있어야 확정(Fix 582)
    w.klines = klines
    w.cycle(CLOSE + 60_000)
    assert w.state()["mode"] == "IDLE"
    w.cycle(CLOSE + 16 * 60_000)
    assert w.state()["mode"] == "WATCH" and w.state()["sig_t"] == CLOSE - H4 and "owe" not in w.state()
    w.cycle(CLOSE + H4 + 60_000)                                    # 감시 중이니 다음 마감도 본다
    assert w.calls != []


@pytest.mark.parametrize("name", NAMES)
def test_debt_does_not_take_armed_slots(monkeypatch, name):
    """밀린 봉 종목이 있어도 무장 종목은 전부 그 회차에 본다(상한 = 무장 종목 수로 꽉 찬 경우)."""
    import dataclasses
    w = World(monkeypatch, name, stale_until=CLOSE + 5 * 60_000)
    w.cycle(CLOSE + 60_000)
    arm = "pumpflip1h" if name == "1h" else "pumpflip"
    for s in ("AUSDT", "ZUSDT"):
        w.r.set(f"{arm}:arm:{s}", "1")
    monkeypatch.setattr(W, "IDLE_CAP", 2)
    if name != "4h":
        monkeypatch.setitem(T.FAMS, name, dataclasses.replace(T.FAMS[name], idle_cap=2))
    w.cycle(CLOSE + 16 * 60_000)
    assert {s for s, _ in w.calls} == {"AUSDT", "XUSDT", "ZUSDT"}
