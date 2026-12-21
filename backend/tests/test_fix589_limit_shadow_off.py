"""Fix 589 — 지정가 그림자(Fix 488 live_lmt) 끄기 스위치 `dir_limit_shadow` (12/22 사장님 「그림자 꺼줘」 · D-232).

워커는 사이클마다 set_limit_shadow(설정값) — 명시적 1/true/on/yes 만 켬, 없음·빈값·이상값 = 끔(기본 끔).
"""
import pytest

from app.services import paper_trading as PT
from tests.test_fix361_paper_trading import _flat15


@pytest.fixture(autouse=True)
def _restore():
    yield
    PT._LMT["on"] = True


def _run(rule="baseline_LONG"):
    series = PT.Series.build(_flat15(60), [])
    fired = PT.evaluate_rules(series, 20)
    t = PT.open_trade(symbol="XUSDT", side="LONG", rule=rule, series=series, j=20, tags=["UP"],
                      chg_24h=1.0, chg_3d=None, chg_5d=None, source="live", fired=fired)
    return PT.manage_trade(t, series)


@pytest.mark.parametrize("raw", [None, "", "0", "off", "false", "no", "x", " 2 ", 0])
def test_기본과_이상값은_끔(raw):
    PT.set_limit_shadow(raw)
    assert PT._LMT["on"] is False
    res = _run()
    assert PT.LMT_ENGINE not in res["engines"] and "live" in res["engines"]


@pytest.mark.parametrize("raw", ["1", "on", " TRUE ", "yes", 1])
def test_명시적_켬(raw):
    PT.set_limit_shadow(raw)
    assert PT._LMT["on"] is True
    assert PT.LMT_ENGINE in _run()["engines"]


def test_꺼도_다른_엔진은_그대로():
    PT.set_limit_shadow("1")
    on = _run()["engines"]
    PT.set_limit_shadow(None)
    off = _run()["engines"]
    assert set(on) - set(off) == {PT.LMT_ENGINE}
    for k in off:
        assert off[k] == on[k]


def test_기준선_아닌_행은_켜도_없음():
    PT.set_limit_shadow("1")
    rule = next(iter(set(PT.evaluate_rules(PT.Series.build(_flat15(60), []), 20)) - set(PT.BASELINE_KEYS)))
    assert PT.LMT_ENGINE not in _run(rule)["engines"]


def test_워커가_설정키로_부른다():
    src = open(PT.__file__.replace("services/paper_trading.py", "workers/paper_trading_worker.py").replace(
        "services\\paper_trading.py", "workers\\paper_trading_worker.py"), encoding="utf-8").read()
    assert "PT.set_limit_shadow(_setting(db, PT.LMT_SHADOW_KEY))" in src
    assert PT.LMT_SHADOW_KEY == "dir_limit_shadow"
