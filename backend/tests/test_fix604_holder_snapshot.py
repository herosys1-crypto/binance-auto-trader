"""Fix 604 — 상위 지갑 하루 한 번 저장 (가짜 응답)."""
import gzip
import json
from datetime import datetime, timedelta, timezone

import pytest
from hypothesis import given, settings, strategies as st

from app.services import holder_snapshot as H

REAL = H.BATCH, H.GAP, H.HOUR_MAX
NOW = datetime(2027, 1, 5, 3, 0, tzinfo=timezone.utc)
addr = lambda i: "0x" + f"{i:040x}"      # noqa: E731


class Net:
    def __init__(self, n=60):
        self.n, self.calls, self.fail, self.t, self.at = n, [], {}, 0.0, []

    def __call__(self, url, **p):
        if "derivatives" in url:
            t = [{"symbol": f"T{i:02d}USDT", "coin_id": f"c{i}", "contract_type": "perpetual"} for i in range(self.n)]
            return {"tickers": t + [{"symbol": "XRPUSDT", "coin_id": "xrp", "contract_type": "perpetual"}, {"symbol": "T00USDC", "coin_id": "c0", "contract_type": "perpetual"}, {"symbol": "NONEUSDT", "coin_id": None, "contract_type": "perpetual"}]}
        if "coins/list" in url:
            return [{"id": f"c{i}", "platforms": {"ethereum": addr(i).upper().replace("0X", "0x")}} for i in range(self.n)] + [{"id": "xrp", "platforms": {}}, {"id": "fake", "symbol": "t00", "platforms": {"ethereum": addr(999)}}]
        c = url.rsplit("/", 1)[1]
        self.calls.append(c)
        self.at.append(self.t)
        f = self.fail.get(c)
        if f == "busy":
            raise H.Busy("HTTP 429")
        if f == "crash":
            raise KeyboardInterrupt
        if f == "odd":
            return {"holders": [{"address": None, "rawBalance": "1", "share": 1}]}
        if f:
            return {"error": {"code": f, "message": "bad"}}
        return {"holders": [{"address": addr(171).replace("ab", "AB"), "balance": 1e25, "rawBalance": "10000000000000000000000001", "share": 4.09}]}


@pytest.fixture(autouse=True)
def d(tmp_path, monkeypatch):
    monkeypatch.setattr(H, "DIR", str(tmp_path / "holders"))
    monkeypatch.setattr(H, "HOUR_MAX", 180)                                # 시험의 셈(25개씩)을 위한 값 — 실제 값은 test_공식_한도 가 본다
    return tmp_path / "holders"


def go(net, now=NOW):
    net.t += 600
    return H.step(now, batch=25, get=net, sleep=lambda s: None, clock=lambda: net.t)


def test_이어_받아_하루_한_번_저장한다(d):
    n = Net()
    assert "25/60" in go(n) and "50/60" in go(n) and "끝 60" in go(n)
    x = json.loads(gzip.decompress((d / "2027-01-05.json.gz").read_bytes()))
    assert len(x["tokens"]) == 60 and "XRPUSDT" not in x["tokens"] and x["tokens"]["T00USDT"]["contract"] == addr(0)      # 티커만 같은 코인이 아니라 coin_id 로
    assert x["tokens"]["T07USDT"]["holders"] == [[addr(171), "10000000000000000000000001", 4.09]]                         # 큰 수를 잃지 않는다
    assert go(n) == "오늘 것 있음" and len(n.calls) == 60 and sorted(p.name for p in d.iterdir()) == ["2027-01-05.json.gz", "rate.json"] and x["complete"] is True


def test_한도에_걸리면_멈추고_다음에_잇는다(d):
    n = Net()
    n.fail[addr(3)] = "busy"
    assert "3/60" in go(n) and len(n.calls) == 4
    n.fail.clear()
    assert "28/60" in go(n)


def load(d, day="2027-01-05"):
    return json.loads(gzip.decompress((d / f"{day}.json.gz").read_bytes()))


def test_막힌_종목은_뒤로_돌리고_날이_바뀌면_받은_만큼_남긴다(d):
    n = Net()
    n.fail[addr(3)] = "busy"
    n.fail[addr(5)] = 150
    for _ in range(8):
        r = go(n)
    assert "58/60" in r and len([c for c in n.calls if c == addr(5)]) == 1
    assert go(n, NOW.replace(hour=0) + timedelta(days=1)) == "아직 시간 아님"
    x = load(d)
    assert x["complete"] is False and len(x["tokens"]) == 58 and set(x["missed"]) == {"T03USDT", "T05USDT"}


def test_전체_장애는_종목을_버리지_않는다(d):
    n = Net()
    n.fail = {addr(i): "busy" for i in range(60)}
    for _ in range(9):
        go(n)
    n.fail = {}
    for _ in range(3):
        r = go(n)
    assert "끝 60종목 · 못 받음 0" in r


def test_이상한_답은_저장하지_않고_다시_받는다(d):
    H1 = {"address": addr(10).replace("0a", "0A"), "balance": 1.5e25, "share": 1}
    bad = [[], {}, "x", None, {"holders": None}, {"holders": []}, {"holders": [H1]}, {"error": "bad"}, {"message": "Forbidden"}]
    bad += [{"holders": [{**H1, "rawBalance": v}]} for v in (None, 1e25, "", "²", "١٢", "-1", "1.5", "9" * 79)] + [{"holders": [{**H1, "rawBalance": "1", "address": None}]}]
    bad += [{"holders": [{**H1, "rawBalance": "1", "share": v}]} for v in ("NaN", "Infinity", -1, None, 10 ** 400, 150, True)]
    bad += [{"holders": [{**H1, "rawBalance": "1", "address": v}]} for v in ("", "0x1", 5)]
    for x in bad:
        with pytest.raises(H.Odd):
            H.fetch_holders("0x1", lambda u, _x=x, **k: _x)
    assert H.fetch_holders("0x1", lambda u, **k: {"holders": [{**H1, "rawBalance": "0"}]}) == [[addr(10), "0", 1.0]]
    n = Net()
    n.fail = {addr(i): "odd" for i in range(60)}
    for _ in range(4):
        assert "0/60" in go(n)
    n.fail, n.t = {}, n.t + 4000
    for _ in range(3):
        r = go(n)
    assert "끝 60종목 · 못 받음 0" in r and load(d)["complete"] is True


def test_늘_이상한_답이_오는_종목은_세_번만_묻는다(d):
    n = Net()
    n.fail[addr(7)] = "odd"
    for _ in range(9):
        r = go(n)
    assert r == "오늘 것 있음" and n.calls.count(addr(7)) == 3 and set(load(d)["missed"]) == {"T07USDT"} and load(d)["complete"] is False


def test_공식_한도(d):
    """freekey: 분당 20 · 시간당 100 · 하루 1,000 · 주 3,000."""
    b, gap, hour = REAL
    assert 60 / gap <= 20 and 6 * b <= hour < 100 and 250 * 7 < 3000
    assert 250 / b * 10 < (24 - H.START_HOUR_UTC) * 60                     # 하루 안에 끝난다


def test_한_시간에_180회까지만_부른다(d):
    n = Net(300)
    r = [H.step(NOW, batch=25, get=n, sleep=lambda s: None, clock=lambda: n.t) for _ in range(9)]
    assert len(n.calls) == H.HOUR_MAX and "시간당 한도" in r[-1]
    n.t += 3599
    assert "시간당 한도" in H.step(NOW, batch=25, get=n, sleep=lambda s: None, clock=lambda: n.t) and len(n.calls) == H.HOUR_MAX
    n.t += 1
    H.step(NOW, batch=25, get=n, sleep=lambda s: None, clock=lambda: n.t)
    assert len(n.calls) == H.HOUR_MAX + 25


def test_시계가_뒤로_갔다_돌아와도_한도를_잊지_않는다(d):
    n, wall = Net(300), {"t": 10_000.0}
    run = lambda t: (wall.update(t=t), H.step(NOW, batch=25, get=n, sleep=lambda s: None, clock=lambda: wall["t"]))      # noqa: E731
    for _ in range(7):
        run(10_000.0)
    run(9_010.0)
    assert len(n.calls) == 180
    run(12_700.0)
    assert len(n.calls) == 185                                            # 뒤로 간 동안의 5번만 일찍 잊는다 — 서비스 한도 200 안
    run(13_600.0)
    assert len(n.calls) == 210


def test_시계가_크게_앞으로_튀어도_하루를_막지_않는다(d):
    n, wall = Net(300), {"t": 1e6 + 21 * 3600}
    run = lambda: H.step(NOW, batch=25, get=n, sleep=lambda s: None, clock=lambda: wall["t"])      # noqa: E731
    run()
    wall["t"] = 1e6
    for k in range(20):
        wall["t"] += 600
        r = run()
    assert "끝 300" in r or r == "오늘 것 있음"


def test_조금씩_계속_오는_답도_끊는다(monkeypatch):
    import threading
    import time
    stop = threading.Event()
    monkeypatch.setattr(H, "GET_SEC", 0.2)
    monkeypatch.setattr(H.requests, "get", lambda *a, **k: stop.wait(20))
    t = time.monotonic()
    with pytest.raises(H.Busy, match="넘음"):
        H._get("http://x")
    k = threading.active_count()
    for _ in range(5):
        with pytest.raises(H.Busy, match="앞선"):                          # 멈춘 조회는 많아야 하나
            H._get("http://x")
    assert threading.active_count() == k and time.monotonic() - t < 5
    stop.set()
    H._stuck[0].join(5)
    with pytest.raises(H.Busy) as e:
        H._get("http://x")
    assert "앞선" not in str(e.value)


def test_잠깐_못_읽은_파일을_지우지_않는다(d, monkeypatch):
    n = Net()
    go(n)
    def deny(*a, **k):
        raise PermissionError
    with monkeypatch.context() as m:
        m.setattr("builtins.open", deny)
        for now in (NOW, NOW + timedelta(days=1)):
            with pytest.raises(PermissionError):
                go(n, now)
    assert (d / "2027-01-05.part.json").exists()
    go(n, NOW.replace(hour=0) + timedelta(days=1))
    assert len(load(d)["tokens"]) == 25


def test_한_차례_시간_상한(d):
    n, m = Net(60), {"t": 0.0}
    def nap(s):
        m["t"] += 100
    H.step(NOW, batch=25, get=n, sleep=nap, clock=lambda: 5.0, mono=lambda: m["t"])
    assert len(n.calls) == 5


def test_토큰이_아닌_종목이_있으면_완성이_아니다(d):
    n = Net()
    n.fail[addr(5)] = 150
    for _ in range(3):
        r = go(n)
    assert "일부만 59" in r and load(d)["complete"] is False
    n2 = Net()
    n2.fail = {addr(i): 150 for i in range(60)}
    for _ in range(4):
        r = go(n2, NOW + timedelta(days=1))
    assert "0/60" in r and not (d / "2027-01-06.json.gz").exists()


def test_완성본을_쓴_직후_꺼져도_다음날_덮어쓰지_않는다(d, monkeypatch):
    n, rm = Net(), H.os.remove
    go(n), go(n)
    def die(p):
        raise KeyboardInterrupt
    monkeypatch.setattr(H.os, "remove", die)
    with pytest.raises(KeyboardInterrupt):
        go(n)
    monkeypatch.setattr(H.os, "remove", rm)
    good = load(d)
    assert go(n, NOW.replace(hour=0) + timedelta(days=1)) == "아직 시간 아님"
    assert load(d) == good and good["complete"] and not list(d.glob("*.part.json"))


def test_응답_코드(monkeypatch):
    class R:
        def __init__(self, c, b): self.status_code, self.b = c, b
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def iter_content(self, n): return iter(self.b if isinstance(self.b, list) else [b"" if self.b is None else json.dumps(self.b).encode()])
    ans = {}
    monkeypatch.setattr(H.requests, "get", lambda *a, **k: ans["r"])
    for c, b in ((403, {"message": "Forbidden"}), (403, {"error": {"code": 1}}), (429, {}), (500, {}), (404, {"x": 1}), (200, None), (301, {})):
        ans["r"] = R(c, b)
        with pytest.raises(H.Busy):
            H._get("http://x")
    monkeypatch.setattr(H, "MAX_BYTES", 100)
    ans["r"] = R(200, [b"1" * 60, b"1" * 60])
    with pytest.raises(H.Busy):
        H._get("http://x")
    ans["r"] = R(200, [b'{"a":', b"1}"])
    assert H._get("http://x") == {"a": 1}
    ans["r"] = R(400, {"error": {"code": 150}})
    with pytest.raises(H.Gone):
        H.fetch_holders("0x1")
    for t, c in (({"status": 1}, []), ([], []), ({"tickers": []}, {"status": 1})):
        with pytest.raises(H.Busy):
            H.fetch_map(lambda u, **k: t if "derivatives" in u else c)


def test_주소는_16진수만_시각은_UTC로(d):
    evil = "0x" + "../" * 13 + "a"
    m = H.fetch_map(lambda u, **k: {"tickers": [{"symbol": f"T{i}USDT", "coin_id": f"c{i}", "contract_type": "perpetual"} for i in range(61)]} if "derivatives" in u
                    else [{"id": f"c{i}", "platforms": {"ethereum": evil if i == 60 else addr(i)}} for i in range(61)])
    assert len(m) == 60 and "T60USDT" not in m
    kst = timezone(timedelta(hours=9))
    assert go(Net(), datetime(2027, 1, 5, 9, 30, tzinfo=kst)) == "아직 시간 아님"
    assert go(Net(), datetime(2027, 1, 5, 3, 0, tzinfo=kst)).startswith("2027-01-04")


@settings(max_examples=80, deadline=None)
@given(ev=st.lists(st.tuples(st.integers(0, 9000), st.integers(0, 400), st.dictionaries(st.integers(0, 59), st.sampled_from(["busy", "crash", "odd", 150]), max_size=12), st.integers(0, 30)),
                   min_size=1, max_size=20))
def test_언제_꺼져도_한도를_지키고_받은_것은_다시_안_받는다(ev):
    """gap = 흐른 시간 · back = 시계가 뒤로 간 초 · fail = 그 차례의 장애(도중에 꺼짐 포함) · lag = 한 종목에 걸린 초."""
    import tempfile
    from pathlib import Path
    old = H.DIR
    with tempfile.TemporaryDirectory() as tmp:
        H.DIR = tmp
        try:
            n, got, off = Net(60), {}, 0
            for gap, back, fail, lag in ev:
                n.t += gap
                off += back
                n.fail = {addr(i): v for i, v in fail.items()}
                now, k = NOW.replace(hour=0) + timedelta(seconds=n.t), len(n.calls)
                day = now.strftime("%Y-%m-%d")

                def nap(_s, lag=lag):
                    n.t += lag
                try:
                    H.step(now, batch=25, get=n, sleep=nap, clock=lambda off=off: 1e6 + n.t - off)
                except KeyboardInterrupt:
                    pass
                new = n.calls[k:]
                assert len(new) == len(set(new)) and not set(new) & got.get(day, set())
                got.setdefault(day, set()).update(c for c in new if n.fail.get(c) in (None, 150))
            assert all(sum(t - 3600 < u <= t for u in n.at) <= H.HOUR_MAX for t in n.at)
            for f in Path(tmp).glob("*.json.gz"):
                x = json.loads(gzip.decompress(f.read_bytes()))
                assert not set(x["tokens"]) & set(x["missed"]) and len(x["tokens"]) + len(x["missed"]) == 60 and x["tokens"]
                assert x["complete"] is (len(x["tokens"]) == 60) and {v["contract"] for v in x["tokens"].values()} <= got[x["day"]]
        finally:
            H.DIR = old


def test_끄면_부르지_않고_장애도_밖으로_안_나간다(monkeypatch):
    import app.core.database as DB
    import app.services.system_settings_service as SS

    class S:
        def __enter__(self): return self
        def __exit__(self, *a): return False
    val, hit = {"v": "0"}, []
    monkeypatch.setattr(DB, "SessionLocal", S)
    monkeypatch.setattr(SS, "SystemSettingsService", lambda db: type("X", (), {"get": lambda self, k: val["v"]})())
    def boom():
        hit.append(1)
        raise H.Busy("x")
    monkeypatch.setattr(H, "step", boom)
    H.run_holder_snapshot_once()
    assert not hit
    for v in (None, ""):
        val["v"] = v
        H.run_holder_snapshot_once()
    assert len(hit) == 2
    val["v"] = 0
    H.run_holder_snapshot_once()
    assert len(hit) == 2
    monkeypatch.setattr(H, "step", lambda: 1 / 0)
    val["v"] = "1"
    H.run_holder_snapshot_once()                                          # 알 수 없는 오류도 밖으로 안 나간다


def test_이른_시간과_깨진_파일(d):
    n = Net()
    assert go(n, NOW.replace(hour=1)) == "아직 시간 아님" and not n.calls
    d.mkdir()
    for t in ("{깨짐", "{}", "[]", '{"day":"2027-01-05","map":{},"tokens":{},"missed":{},"tries":{}}'):
        (d / "2027-01-05.part.json").write_text(t, encoding="utf-8")
        (d / "rate.json").write_text('{"a":1}', encoding="utf-8")
        assert "25/60" in go(n)


def test_목록이_이상하면_아무것도_저장하지_않는다(d):
    with pytest.raises(H.Busy):
        go(Net(10))
    assert not d.exists()
