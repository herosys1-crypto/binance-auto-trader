"""Fix 585 — 공지 감시가 빈 페이지(HTTP 202·WAF 확인 응답)를 정상으로 넘기던 결함.

네트워크·텔레그램·DB 를 쓰지 않는다(가짜 응답·가짜 Redis·가짜 전송).
"""
import hashlib
from types import SimpleNamespace

import pytest
import requests
from hypothesis import given, settings
from hypothesis import strategies as st

from app.workers import binance_changelog_monitor as M

URL = "https://example.test/changelog"
NAME = "page"
DAY = 86400
CYCLE = 6 * 3600


class FakeRedis:
    def __init__(self):
        self.now = 0
        self.data = {}

    def _live(self, key):
        item = self.data.get(key)
        if item is None:
            return None
        if item[1] is not None and self.now >= item[1]:
            del self.data[key]
            return None
        return item

    def get(self, key):
        item = self._live(key)
        return item[0] if item else None

    def set(self, key, value, ex=None):
        self.data[key] = (str(value), self.now + ex if ex else None)
        return True

    def expire(self, key, sec):
        item = self._live(key)
        if not item:
            return False
        self.data[key] = (item[0], self.now + sec)
        return True

    def incr(self, key):
        item = self._live(key)
        n = int(item[0]) + 1 if item else 1
        self.data[key] = (str(n), item[1] if item else None)
        return n

    def pipeline(self, transaction=True):
        assert transaction
        return FakePipe(self)

    def delete(self, *keys):
        return sum(self.data.pop(k, None) is not None for k in keys)


class FakePipe:
    """MULTI/EXEC: execute 때 전부 적용되거나 하나도 적용되지 않는다."""
    def __init__(self, redis):
        self.redis, self.ops = redis, []

    def set(self, *a, **k):
        self.ops.append((a, k))

    def execute(self):
        before = dict(self.redis.data)
        try:
            for a, k in self.ops:
                self.redis.set(*a, **k)
        except Exception:
            self.redis.data = before
            raise


def resp(body="", status=200, headers=None):
    r = requests.Response()
    r.status_code = status
    r._content = body.encode("utf-8")
    r.encoding = "utf-8"
    r.headers.update(headers or {})
    r.url = URL
    return r


BLOCKED = dict(body="", status=202, headers={"x-amzn-waf-action": "challenge"})


class World:
    def __init__(self, mp, urls=((NAME, URL),), cfg=(2, 7)):
        self.redis = FakeRedis()
        self.pages = {}
        self.sent = []
        self.send_ok = True
        mp.setattr(M, "get_redis_client", lambda: self.redis)
        mp.setattr(M, "_MONITORED_URLS", tuple(urls))
        mp.setattr(M, "_load_fail_settings", lambda: cfg)
        mp.setattr(M, "_send_alert", self._send)
        mp.setattr(M.requests, "get", self._get)

    def _get(self, url, **_):
        p = self.pages[url]
        if isinstance(p, Exception):
            raise p
        return resp(**p)

    def _send(self, title, body):
        self.redis.now += 5               # 전송에 걸리는 시간
        self.sent.append((title, body))
        return self.send_ok

    def run(self, page=None, url=URL):
        if page is not None:
            self.pages[url] = page
        before = len(self.sent)
        M.run_binance_changelog_monitor_once()
        self.redis.now = (self.redis.now // CYCLE + 1) * CYCLE
        return [t for t, _ in self.sent[before:]]

    def base(self, name=NAME):
        return self.redis.get(M._HASH_KEY_TPL.format(name=name)), self.redis.get(M._BODY_KEY_TPL.format(name=name))


@pytest.fixture
def w(monkeypatch):
    return World(monkeypatch)


def sha(s):
    return hashlib.sha256(s.encode()).hexdigest()


OK = dict(body="line a\nline b")
NEW = dict(body="line a\nline b\nlistenKey removed")


def is_fail(t):
    return "감시 안 됨" in t


def is_recover(t):
    return "감시 복구" in t


def is_change(t):
    return "변경 감지" in t


@pytest.mark.parametrize("page", [
    BLOCKED,
    dict(body="", status=200),
    dict(body=" \n\t ", status=200),
    dict(body="text", status=202),
    dict(body="text", status=200, headers={"x-amzn-waf-action": "captcha"}),
    dict(body="text", status=200, headers={"X-Amzn-Waf-Action": ""}),
    dict(body="err", status=503),
    requests.ConnectionError("down"),
])
def test_unreadable_is_failure_and_keeps_baseline(w, page):
    w.run(OK)
    assert w.run(page) == []          # 1회는 조용(일시 오류)
    assert w.base() == (sha(OK["body"]), OK["body"])
    titles = w.run(page)
    assert len(titles) == 1 and is_fail(titles[0])
    assert w.base() == (sha(OK["body"]), OK["body"])


def test_first_run_blocked_stores_nothing(w):
    w.run(BLOCKED)
    assert w.base() == (None, None)


def test_realert_every_week_not_every_cycle(w):
    w.run(OK)
    w.pages[URL] = BLOCKED
    fails = [i for i in range(4 * 15) for t in w.run() if is_fail(t)]
    assert fails == [1, 29, 57]       # 2번째 실패 · 7일(28회차) 뒤 · 다시 7일 뒤


def test_failed_send_is_retried_next_cycle(w):
    w.run(OK)
    w.run(BLOCKED)
    w.send_ok = False
    assert len(w.run()) == 1
    w.send_ok = True
    assert len(w.run()) == 1
    assert w.run() == []


def test_recovery_reports_changes_made_while_blind(w):
    w.run(OK)
    for _ in range(4 * 40):           # 기준 TTL 30일보다 긴 40일 장애
        w.run(BLOCKED)
    titles = w.run(NEW)
    assert [is_recover(t) for t in titles].count(True) == 1
    assert [is_change(t) for t in titles].count(True) == 1
    assert "listenKey removed" in w.sent[-1][1] + w.sent[-2][1]
    assert w.run() == []


def test_recovery_told_even_when_quiet_period_just_ended(w):
    w.run(OK)
    w.run(BLOCKED)
    w.run(BLOCKED)
    for _ in range(27):
        assert w.run(BLOCKED) == []
    w.redis.now += 1
    assert any(map(is_recover, w.run(OK)))   # 7일 조용 기간이 막 끝난 회차


def test_recovery_send_failure_is_retried(w):
    w.run(OK)
    w.run(BLOCKED)
    w.run(BLOCKED)
    w.send_ok = False
    assert any(map(is_recover, w.run(OK)))
    w.send_ok = True
    assert any(map(is_recover, w.run(OK)))
    assert w.run(OK) == []


def test_short_glitch_no_alert_and_counter_resets(w):
    w.run(OK)
    for _ in range(5):
        assert w.run(BLOCKED) == []
        assert w.run(OK) == []


@pytest.mark.parametrize("body", ["", None])
def test_empty_baseline_already_in_production_is_discarded(w, body):
    w.redis.set(M._HASH_KEY_TPL.format(name=NAME), sha(""))
    if body is not None:
        w.redis.set(M._BODY_KEY_TPL.format(name=NAME), body)
    assert w.run(OK) == []
    assert w.base() == (sha(OK["body"]), OK["body"])
    assert len(w.run(NEW)) == 1


def test_one_page_blocked_does_not_hide_other(monkeypatch):
    other = "https://example.test/b"
    w = World(monkeypatch, urls=((NAME, URL), ("b", other)))
    w.pages = {URL: BLOCKED, other: OK}
    w.run()
    w.pages[other] = NEW
    titles = w.run()
    assert any(map(is_change, titles)) and any(map(is_fail, titles))


def test_two_blocked_pages_make_one_message(monkeypatch):
    other = "https://example.test/b"
    w = World(monkeypatch, urls=((NAME, URL), ("b", other)))
    w.pages = {URL: BLOCKED, other: BLOCKED}
    w.run()
    assert len(w.run()) == 1
    assert URL in w.sent[0][1] and other in w.sent[0][1]


def test_redis_errors_do_not_kill_job(w, monkeypatch):
    def boom(*a, **k):
        raise ConnectionError("redis")
    for m in ("get", "set", "expire", "incr", "delete"):
        monkeypatch.setattr(w.redis, m, boom)
    w.run(BLOCKED)
    w.run(OK)


def test_official_connector_changelog_is_monitored():
    urls = [u for _, u in M._MONITORED_URLS]
    assert any(u.startswith("https://raw.githubusercontent.com/binance/binance-connector-python/")
               and "usds_futures" in u for u in urls)
    assert len(urls) == 3


@pytest.mark.parametrize("raw,want", [
    ({}, (2, 7)),
    ({"binance_notice_fail_alert_count": "3", "binance_notice_fail_realert_days": "1"}, (3, 1)),
    ({"binance_notice_fail_alert_count": "0", "binance_notice_fail_realert_days": "x"}, (2, 7)),
    ({"binance_notice_fail_alert_count": "inf", "binance_notice_fail_realert_days": "999"}, (2, 7)),
])
def test_settings(monkeypatch, raw, want):
    class Svc:
        def __init__(self, db):
            pass

        def get(self, key, default=None):
            return raw.get(key, default)
    monkeypatch.setattr("app.core.database.SessionLocal", lambda: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr("app.services.system_settings_service.SystemSettingsService", Svc)
    assert M._load_fail_settings() == want


def test_settings_db_down_uses_default(monkeypatch):
    def boom():
        raise RuntimeError("db")
    monkeypatch.setattr("app.core.database.SessionLocal", boom)
    assert M._load_fail_settings() == (2, 7)


@pytest.mark.parametrize("status,want", [("SENT", True), ("FAILED", False)])
def test_send_alert_checks_real_status(monkeypatch, status, want):
    class Svc:
        def __init__(self, db):
            pass

        def send_system_alert(self, *, title, body):
            return SimpleNamespace(send_status=status)
    monkeypatch.setattr("app.core.database.SessionLocal", lambda: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(M, "NotificationService", Svc)
    assert M._send_alert("t", "b") is want


def test_change_is_not_lost_when_send_fails(w):
    w.run(OK)
    w.send_ok = False
    assert any(map(is_change, w.run(NEW)))
    assert w.base()[1] == OK["body"]
    w.send_ok = True
    assert any(map(is_change, w.run(NEW)))
    assert "listenKey removed" in w.sent[-1][1]
    assert w.run(NEW) == []


def test_change_held_by_dedup_is_told_after_24h(w):
    w.run(OK)
    assert len(w.run(NEW)) == 1
    later = dict(body=NEW["body"] + "\nendpoint shutdown")
    out = [w.run(later) for _ in range(6)]
    assert sum(map(len, out)) == 1
    assert list(map(len, out)) == [0, 0, 0, 1, 0, 0]   # 정확히 24시간 뒤 회차
    assert "endpoint shutdown" in w.sent[-1][1]


@pytest.mark.parametrize("blocked_cycles", [1, 2])
def test_change_during_outage_is_told_on_recovery_cycle(w, blocked_cycles):
    w.run(OK)
    w.run(NEW)                                  # 24시간 중복 방지 시작
    for _ in range(blocked_cycles):
        w.run(BLOCKED)
    later = dict(body=NEW["body"] + "\nendpoint shutdown")
    assert any(map(is_change, w.run(later)))     # 기다리지 않고 복구된 그 회차에
    assert w.run(later) == []


def test_marker_write_failure_does_not_mute_next_outage(w, monkeypatch):
    w.run(OK)
    w.run(BLOCKED)
    real = w.redis.set

    def fail_open_write(key, *a, **k):
        if "fail_open" in key:
            raise ConnectionError("redis")
        return real(key, *a, **k)
    monkeypatch.setattr(w.redis, "set", fail_open_write)
    w.run(BLOCKED)
    monkeypatch.setattr(w.redis, "set", real)
    w.run(OK)
    w.run(BLOCKED)
    assert any(map(is_fail, w.run(BLOCKED)))


def test_baseline_update_failure_keeps_real_diff(w, monkeypatch):
    w.run(OK)
    real = w.redis.set
    monkeypatch.setattr(w.redis, "set", lambda key, *a, **k: (_ for _ in ()).throw(ConnectionError())
                        if ":body:" in key else real(key, *a, **k))
    w.run(NEW)
    monkeypatch.setattr(w.redis, "set", real)
    w.run(NEW)
    assert len(w.sent) == 2 and all("+ listenKey removed" in b for _, b in w.sent)


def test_three_big_changes_fit_in_one_telegram(monkeypatch):
    urls = list(M._MONITORED_URLS)                 # 실제 이름·주소 길이
    w = World(monkeypatch, urls=urls)
    for _, u in urls:
        w.pages[u] = OK
    w.run()
    for _, u in urls:
        w.pages[u] = dict(body="\n".join(f"{i} removed discontinued listenkey migration userdatastream websocket " + "z" * 300 for i in range(60)))
    w.run()
    title, body = w.sent[-1]
    assert len(title) + 2 + len(body) <= 4000     # _send_telegram 이 자르는 길이
    assert all(u in body for _, u in urls)


READ_FAILS = [BLOCKED, dict(body=""), dict(body=" \n"), dict(body="x", status=202), dict(body="x", status=503),
              requests.Timeout("t")]


@settings(max_examples=300, deadline=None)
@given(st.one_of(st.integers(1, 4), st.just(20)), st.one_of(st.integers(1, 3), st.just(30)),
       st.lists(st.tuples(st.one_of(st.sampled_from("abc"), st.integers(0, len(READ_FAILS) - 1)), st.booleans()),
                max_size=70).flatmap(lambda xs: st.integers(0, 130).map(lambda n: [(0, True)] * n + xs)))
def test_invariants(threshold, days, steps):
    """I1 기준 = 마지막으로 알린(또는 처음 읽은) 정상 본문 · I2 실패 알림 조건 · I3 복구 ≤ 실패 알림
    · I4 조용한 24시간이 지나고 전송되면 기준 = 지금 본문(변경 유실 없음)."""
    with pytest.MonkeyPatch.context() as mp:
        w = World(mp, cfg=(threshold, days))
        base, streak, quiet_until, dedup_until, opened, fails_ok, recovers_ok = None, 0, -1, -1, False, 0, 0
        for kind, ok in steps:
            w.send_ok = ok
            now = w.redis.now
            blocked = isinstance(kind, int)
            titles = w.run(READ_FAILS[kind] if blocked else dict(body=f"body {kind}"))
            if blocked:
                streak += 1
                due = streak >= threshold and now >= quiet_until
                assert list(map(is_fail, titles)) == [True] * due
                if due and ok:
                    quiet_until, opened = now + days * DAY, True
                    fails_ok += 1
            else:
                body, was_failing, streak = f"body {kind}", streak > 0, 0
                assert sum(map(is_recover, titles)) == int(opened)
                if opened and ok:
                    opened, quiet_until = False, -1
                    recovers_ok += 1
                changed = base is not None and base != body and (was_failing or now >= dedup_until)
                assert sum(map(is_change, titles)) == int(changed)
                if base is None:
                    base = body
                elif changed and ok:
                    base, dedup_until = body, now + DAY
            assert w.base() == ((sha(base), base) if base else (None, None))
            assert recovers_ok <= fails_ok


@settings(max_examples=200, deadline=None)
@given(st.lists(st.tuples(st.sampled_from(["blocked", "a", "b"]),
                          st.sets(st.sampled_from(["get", "set", "expire", "incr", "delete"]))), max_size=25))
def test_redis_partial_failures_never_lose_a_change(steps):
    """명령 일부가 실패해도 작업이 죽지 않고, Redis 가 돌아오면 마지막 변경을 결국 알린다."""
    with pytest.MonkeyPatch.context() as mp:
        w = World(mp)
        w.run(dict(body="start"))
        real = {m: getattr(w.redis, m) for m in ("get", "set", "expire", "incr", "delete")}

        def boom(*a, **k):
            raise ConnectionError("redis")
        for kind, broken in steps:
            for m, fn in real.items():
                setattr(w.redis, m, boom if m in broken else fn)
            w.run(BLOCKED if kind == "blocked" else dict(body=kind))
        for m, fn in real.items():
            setattr(w.redis, m, fn)
        for _ in range(6):
            w.run(dict(body="final notice"))
        assert sum("+ final notice" in b for _, b in w.sent) == 1
        assert w.base() == (sha("final notice"), "final notice")


def test_half_written_baseline_still_gives_a_real_diff(w, monkeypatch):
    real, calls = w.redis.set, []

    def second_fails(*a, **k):
        calls.append(a)
        if len(calls) == 2:
            raise ConnectionError("redis")
        return real(*a, **k)
    monkeypatch.setattr(w.redis, "set", second_fails)
    w.run(OK)                       # 첫 저장이 중간에 끊김
    w.run(OK)
    assert len(w.run(NEW)) == 1
    assert "+ listenKey removed" in w.sent[-1][1]
