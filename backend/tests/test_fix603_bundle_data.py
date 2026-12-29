"""Fix 603 — 일봉·펀딩비 받기 (가짜 응답)."""
import pytest

np = pytest.importorskip("numpy")
from app.services import bundle_data as DT
from app.services.bundle_logics import DAY, WINDOW

T = 20_800 * DAY
H = 3_600_000


class C:
    def __init__(self, syms, every=8):
        self.syms, self.every, self.calls, self.down, self.jit = syms, every, [], 0, 7

    def get_klines(self, *, symbol, interval, limit, start_time):
        if self.down:
            self.down -= 1
            raise RuntimeError("x")
        self.calls.append(symbol)
        end = T if symbol != "HALTUSDT" else T - 5 * DAY
        return [[t, "1", "2", "0.5", "1.5", "9", t + DAY - 1, "77"] for t in range(start_time, end + 1, DAY)][:limit]

    def get_funding_rates(self, *, symbol, start_time, end_time, limit):
        self.calls.append(symbol)
        out = []
        for t in range(start_time // H * H, end_time + 1, H):
            if t // H % self.every == 0:
                for i, s in enumerate([symbol] if symbol else self.syms):
                    x = t + (i % self.jit)
                    if start_time <= x <= end_time:
                        out.append({"symbol": s, "fundingTime": x, "fundingRate": str((t // H % 97) / 1e5)})
        return sorted(out, key=lambda x: x["fundingTime"])[:limit]


@pytest.fixture(autouse=True)
def tmp(tmp_path, monkeypatch):
    monkeypatch.setattr(DT, "PATH", str(tmp_path / "var" / "f.npz"))
    DT._BARS.update(day=None, bars={})


KW = dict(sleep=lambda s: None, clock=lambda: 0.0)


def test_일봉은_이어서_받고_멈춘_종목은_뺀다():
    syms = [f"S{i}USDT" for i in range(60)] + ["HALTUSDT"]
    c, t = C(syms), iter(range(1000))
    with pytest.raises(DT.NotReady):
        DT.fetch_bars(c, syms, T, 30, sleep=lambda s: None, clock=lambda: next(t))
    n = len(c.calls)
    b = DT.fetch_bars(c, syms, T, 1, **KW)
    assert 0 < n < 61 and len(c.calls) == 61 and len(b) == 60 and "HALTUSDT" not in b
    assert len(b["S0USDT"]) == WINDOW and b["S0USDT"][-1] == [T, 1.0, 2.0, 0.5, 1.5, 77.0]


def test_일봉_오류가_이어지면_다음_차례():
    c = C(["AUSDT"])
    c.down = 9
    with pytest.raises(DT.NotReady):
        DT.fetch_bars(c, ["AUSDT"], T, 1, **KW)


def test_오늘_봉이_아직_없으면_다음_차례(monkeypatch):
    c = C(["HALTUSDT"] * 1)
    with pytest.raises(DT.NotReady):
        DT.fetch_bars(c, ["HALTUSDT"], T, 1, **KW)
    assert DT._BARS["bars"] == {}


def test_펀딩비_처음과_이어받기가_같다():
    syms = [f"S{i}USDT" for i in range(400)][:12]
    a = DT.update_funding(C(syms), syms, T, 1, **KW)
    assert len(a["S0USDT"][0]) == (WINDOW - 1) * 3 + 1 and a["S3USDT"][0][-1] == T // H
    c = C(syms + [f"X{i}USDT" for i in range(500)])                 # 한 시각에 512건 → 쪽이 시각 가운데서 갈린다
    b = DT.update_funding(c, syms, T + DAY, 1, **KW)
    assert set(c.calls) == {None}
    import os
    os.remove(DT.PATH)
    full = DT.update_funding(C(syms), syms, T + DAY, 1, **KW)
    for s in syms:
        assert np.array_equal(b[s][0], full[s][0]) and np.allclose(b[s][1], full[s][1])


def test_펀딩비는_끊겨도_받은_만큼_남는다():
    syms, t = [f"S{i}USDT" for i in range(9)], iter(range(1000))
    c = C(syms)
    with pytest.raises(DT.NotReady):
        DT.update_funding(c, syms, T, 8, sleep=lambda s: None, clock=lambda: next(t))
    n = len(c.calls)
    DT.update_funding(c, syms, T, 1, **KW)
    assert 0 < n < 18 and len(c.calls) <= 18 + 2
    c2 = C(syms)
    DT.update_funding(c2, syms, T, 1, **KW)
    assert not c2.calls


def test_깨진_파일은_다시_받는다():
    import os
    os.makedirs(os.path.dirname(DT.PATH))
    open(DT.PATH, "wb").write(b"broken")
    assert len(DT.update_funding(C(["AUSDT"]), ["AUSDT"], T, 1, **KW)["AUSDT"][0]) > 1000


def test_오늘_봉이_늦은_종목은_다음에_다시_받는다(monkeypatch):
    c = C([])
    syms = [f"S{i}USDT" for i in range(99)] + ["LATEUSDT"]
    old = c.get_klines
    late = [True]
    monkeypatch.setattr(c, "get_klines", lambda **k: old(**k)[:-1] if k["symbol"] == "LATEUSDT" and late[0] else old(**k))
    assert "LATEUSDT" not in DT.fetch_bars(c, syms, T, 1.0, **KW)
    late[0] = False
    n = len(c.calls)
    assert "LATEUSDT" in DT.fetch_bars(c, syms, T, 1.0, **KW) and len(c.calls) == n + 1
