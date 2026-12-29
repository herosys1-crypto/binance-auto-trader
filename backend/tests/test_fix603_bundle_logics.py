"""Fix 603 — 앱 계산(bundle_logics)이 시험 코드(scripts/entry_condition_study)와 같은 답을 내는가 · 미래를 안 보는가. 지어낸 시세 · 네트워크 없음."""
import os
import sys

import pytest

np = pytest.importorskip("numpy")
from app.services import bundle_logics as BL

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "entry_condition_study"))
D1 = 20_800


def fake(m=45, seed=7):
    """45종목 · 499일. 일부는 늦게 상장, 하나는 중간에 사라진다."""
    g = np.random.default_rng(seed)
    syms = sorted(["BTCUSDT", "USDCUSDT"] + [f"C{i:02d}USDT" for i in range(m - 2)])
    bars, fund = {}, {}
    mk = g.normal(0.0005, 0.02, BL.WINDOW)
    for j, s in enumerate(syms):
        px, first = 10.0 * (j + 1), (0 if j % 7 or s == "BTCUSDT" else 150)
        rows, drift = [], g.normal(0, 0.004, BL.WINDOW // 40 + 1).repeat(40)
        for i in range(BL.WINDOW):
            o = px * (1 + g.normal(0, 0.001))
            c = o * np.exp(mk[i] * g.uniform(0.5, 1.5) + drift[i] + g.normal(0, 0.03))
            h, lo = max(o, c) * (1 + abs(g.normal(0, 0.012))), min(o, c) * (1 - abs(g.normal(0, 0.012)))
            px = c
            if i >= first and not (s == "C05USDT" and i > 400):
                rows.append([(D1 - BL.WINDOW + 1 + i) * BL.DAY, o, h, lo, c, float(np.exp(g.normal(18 + (j % 5) * 0.4, 0.2)))])
        bars[s] = rows
        hh = np.arange((D1 - BL.WINDOW + 1 + first) * 24, D1 * 24 + 1, 8)
        fund[s] = (hh, g.normal(0.0001, 0.0004, len(hh)) + g.normal(0, 0.0002))
    return bars, fund


@pytest.fixture(scope="module")
def P():
    b, f = fake()
    return BL.panel(b, f, D1 * BL.DAY)


@pytest.fixture(scope="module")
def study(P):
    """시험 코드의 daily() 를 같은 자료로."""
    import ai_six_logics_study_2026_12_27 as M
    import breakout_trail_study_2026_12_27 as X
    mp = pytest.MonkeyPatch()
    mp.setattr(X, "panel", lambda *_a: (P["syms"], P["t0"], *(P[k] for k in "OHLCQ"), None))
    mp.setattr(M, "funding", lambda *_a: (P["sig"], P["bar"], P["cs"], P["cb"]))
    Q = M.daily()
    Q["end"] = P["end"]                                             # 앱은 오늘 시가가 있는 종목을 상장폐지로 보지 않는다
    yield M, X, Q
    mp.undo()


def rets(E):
    return E[1:] / E[:-1] - 1


@pytest.mark.parametrize("name", ["G1", "G2", "G3"])
def test_G_같은_수익(P, study, name):
    M, _, Q = study
    n = len(P["C"])
    r, h = BL.run_g(name, P, BL.features(P))
    ref = rets(np.asarray(M.run_g(name, Q, 0.001, 0, BL.START, n)[0]))
    k = min(len(ref), n - BL.START - 1)
    np.testing.assert_allclose(r[BL.START:BL.START + k], ref[:k], atol=1e-9)
    assert np.abs(h).sum() > 0


def test_C1_같은_수익(P, study, monkeypatch):
    M, _, Q = study
    old = M.Lots.open

    def fixed(s, i, j, side, notional, hedge):                      # 시험 코드는 다시 산 종목의 첫날 펀딩비를 옛 가격으로 셈한다(하루 0.01% 안팎) — 앱은 산 가격
        s.px(i, j)
        old(s, i, j, side, notional, hedge)
    monkeypatch.setattr(M.Lots, "open", fixed)
    n = len(P["C"])
    r, h = BL.run_c1(P, BL.features(P))
    ref = rets(np.asarray(M.run_lots("C1", Q, 0.001, 0, BL.START, n)[0]))
    k = min(len(ref), n - BL.START - 1)
    np.testing.assert_allclose(r[BL.START:BL.START + k], ref[:k], atol=1e-9)
    assert np.abs(h).sum() > 0


def test_BRK_같은_수익(P, study):
    _, X, _ = study
    F = np.where(P["cb"] > 0, P["bar"], np.nan)
    n = len(P["C"]) - 1                                             # 오늘(시가만 있는 날)은 시험 코드에 없다
    cut = {**P, **{k: P[k][:n] for k in ("O", "H", "L", "C", "Q", "bar", "cb")}}
    ref = np.asarray(X.simulate(*(cut[k] for k in "OHLCQ"), F[:n], BL.START - 5, 0.001, 0)[0])
    r, _ = BL.run_brk(cut)
    k = min(len(ref), n)
    np.testing.assert_allclose(r[BL.START:k], ref[BL.START:k], atol=1e-9)
    assert np.abs(r).sum() > 0


def test_바구니_같은_비중(P, study):
    import basket_ls_study_2026_12_27 as B
    a, b = BL.basket_weights(P["C"], P["Q"]), B.raw_weights(P["C"], P["Q"])
    F = np.where(P["cb"] > 0, P["bar"], np.nan)
    for k in "TMX":
        np.testing.assert_allclose(a[k], b[k], atol=1e-12)
        s = B.scaled(b[k], P["O"], P["C"], F, 0.001, 0)
        np.testing.assert_allclose(BL.basket_scaled(a[k], P), s, atol=1e-9)
        r, _, h = B.pnl(s, P["O"], P["C"], F, 0.001, 0)
        r2, h2 = BL.basket_run(BL.basket_scaled(a[k], P), P, 0.001)
        np.testing.assert_allclose(r2[:-1], r[:len(r2) - 1], atol=1e-9)
        np.testing.assert_allclose(h2, h, atol=1e-9)
        assert np.abs(h2[-1]).sum() > 0


def test_목표는_오늘_시가_뒤의_값을_안_본다():
    b, f = fake()
    w, info = BL.targets(BL.panel(b, f, D1 * BL.DAY))
    for s in b:
        if b[s][-1][0] == D1 * BL.DAY:
            b[s][-1][2:] = [9e9, 1e-9, 5e5, 9e15]                   # 오늘 고가·저가·종가·거래대금을 엉터리로
        h, r = f[s]
        f[s] = (np.append(h, [D1 * 24 + 4, D1 * 24 + 8]), np.append(r, [9.0, -9.0]))
    w2, _ = BL.targets(BL.panel(b, f, D1 * BL.DAY))
    assert w == w2 and len(w) > 10 and any(v > 0 for v in w.values()) and any(v < 0 for v in w.values())
    assert set(info["share"]) == set(BL.NAMES) and 0 < info["gross"] < 3


def test_BTC가_없으면_계산하지_않는다():
    b, f = fake()
    b["BTCUSDT"] = b["BTCUSDT"][:-1]
    with pytest.raises(ValueError):
        BL.targets(BL.panel(b, f, D1 * BL.DAY))
