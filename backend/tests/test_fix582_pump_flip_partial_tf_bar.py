"""Fix 582: 마감 직전에 보관된 마감 봉(4H·1h·일봉) 응답 — 마지막 봉이 덜 만들어진 값인데 시각만 보고 확정으로 믿지 않는다.

4H 봉은 3분 보관되는 공용 응답(심볼·4h·200개)을 다른 잡(차트 패턴 6시간마다)과 같이 쓴다. 그 잡이 마감 직전에 받아 두면 마감 1분 뒤
회차가 덜 찬 봉을 「방금 마감된 봉」으로 읽어 잘못된 종가로 신호·진입을 판정하고, 커서가 지나가 다시 보지 않았다.
"""
import json
from unittest import mock

import pytest

from app.services import pump_flip as PF
from app.workers import pump_flip_tf_worker as T
from app.workers import pump_flip_worker as W

KINDS = {"4h": (W.H4, None), "4hx": (W.H4, T.FAMS["4hx"]), "1h": (T.FAMS["1h"].tf_ms, T.FAMS["1h"]), "1d": (T.D1, T.FAMS["1d"])}
T0 = 1_760_000_000_000 // T.D1 * T.D1
N = 170
MIN = 60_000


def _rows(tf, at, final=1.5):
    """at 시각에 거래소가 주는 봉 — 마지막 봉(N−1)은 마감 전이면 덜 찬 값(1.2), 마감 뒤면 확정 값 + 진행 중 봉."""
    close = T0 + N * tf
    rows = [[T0 + i * tf, 1.0, 1.01, 0.99, 1.0, 0, 0, 0] for i in range(N - 1)]
    last = T0 + (N - 1) * tf
    if at < close:
        return rows + [[last, 1.0, 1.2, 0.99, 1.2, 0, 0, 0]]
    return rows + [[last, 1.0, 1.6, 0.99, final, 0, 0, 0], [close, final, final, final, final, 0, 0, 0]]


def _enter_at_close(state, b, p, tf_ms=W.H4):
    """종가가 1.3 아래면 SHORT 진입 — 덜 찬 값(1.2)에서만 나는 거짓 신호."""
    x = b[-1]
    if state.get("mode") in ("SHORT", "LONG") or not 1.1 < x["c"] < 1.3:
        return dict(state), []
    s = {"mode": "SHORT", "entry": x["c"], "entry_t": x["t"] + tf_ms, "sig_t": x["t"], "last_sig_t": x["t"], "sl": x["c"] * 1.1, "tp": x["c"] * 0.9}
    return s, [{"type": "open", "side": "SHORT", "price": x["c"], "t": s["entry_t"], "sl": s["sl"], "tp": s["tp"]}]


def _run(kind, st, rows, now):
    fam = KINDS[kind][1]

    def fetch(sym, iv, n, start=None):
        return rows if iv != "15m" else []
    return (W.process_symbol("XUSDT", st, fetch, now, PF.Params()) if fam is None
            else T.process_symbol("XUSDT", st, fetch, now, PF.Params(), fam))


@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize("kind", sorted(KINDS))
def test_response_kept_from_before_close_is_not_judged(kind, known, caplog):
    tf, fam = KINDS[kind]
    key = "last4" if fam is None else "lastb"
    close = T0 + N * tf
    st0 = {"mode": "IDLE", key: close - 2 * tf, "last15": 0} if known else {}
    with caplog.at_level("INFO"), mock.patch.object(PF, "on_4h_close", _enter_at_close):
        s, ev = _run(kind, st0, _rows(tf, close - MIN), close + MIN)
        assert caplog.text.count(f"XUSDT {kind} 마감 직전에") == 1      # 운영에서 실제로 일어나는지 로그로 본다
        assert ev == [] and s[key] == st0.get(key, 0)          # 커서 그대로 — 다음 회차(4H 는 :04 재시도)가 다시 본다
        s2, ev2 = _run(kind, s, _rows(tf, close + 4 * MIN), close + 4 * MIN)
        assert ev2 == [] and s2[key] == close - tf             # 확정 종가(1.5)에는 신호가 없다
        s3, ev3 = _run(kind, s, _rows(tf, close + 4 * MIN, final=1.25), close + 4 * MIN)
        assert [(e["type"], e["price"], e["t"]) for e in ev3] == [("open", 1.25, close)]     # 확정 값으로 진입


def test_later_bar_proves_the_bar_is_final_even_if_forming_bar_is_missing():
    """마감된 봉 뒤의 봉이 하나라도 있으면 그 봉은 확정 — 과거 시각의 눈으로 볼 때(밀린 봉 판정)와 거래소 빈 곳에서 멈추지 않는다."""
    tf, close = W.H4, T0 + N * W.H4
    rows = _rows(tf, close + MIN, final=1.25)[:-1] + [[close + tf, 1, 1, 1, 1, 0, 0, 0]]
    with mock.patch.object(PF, "on_4h_close", _enter_at_close):
        s, ev = _run("4h", {"mode": "IDLE", "last4": close - 2 * tf, "last15": 0}, rows, close + MIN)
    assert [e["type"] for e in ev] == ["open"] and s["last4"] == close - tf


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_exit_is_not_delayed_by_an_unfinished_bar_response(kind):
    """보유 중이면 마감 봉 판정만 미루고 15분봉 청산은 그 회차에 기록한다."""
    tf, fam = KINDS[kind]
    key, close, m15 = ("last4" if fam is None else "lastb"), T0 + N * tf, W.M15
    st0 = {"mode": "SHORT", "entry": 1.0, "entry_t": close - tf, "sl": 1.1, "tp": 0.5, key: close - 2 * tf, "last15": close - m15}
    now = close + m15 + MIN
    r15 = [[close, 1.0, 1.2, 0.99, 1.0, 0, 0, 0], [close + m15, 1.0, 1.0, 1.0, 1.0, 0, 0, 0]]

    def fetch(sym, iv, n, start=None):
        return r15 if iv == "15m" else _rows(tf, close - MIN)
    s, ev = (W.process_symbol("XUSDT", st0, fetch, now, PF.Params()) if fam is None
             else T.process_symbol("XUSDT", st0, fetch, now, PF.Params(), fam))
    assert [(e["type"], e["why"], e["t"]) for e in ev] == [("close", "손절", close + m15)]


def test_retry_run_picks_the_symbol_again_after_cache_expiry():
    """:01 회차에 건너뛴 종목은 :04 재시도 대상이고, 4H 보관 시간(3분)은 마감 직전에 담겼어도 그 전에 끝난다."""
    from app.integrations.binance.client import _KLINE_TTL
    close = T0 + N * W.H4
    with mock.patch.object(PF, "on_4h_close", _enter_at_close):
        s, _ = _run("4h", {"mode": "IDLE", "last4": close - 2 * W.H4, "last15": 0}, _rows(W.H4, close - 1), close + MIN)
    assert W.pending_4h(json.loads(json.dumps(s)), close + 4 * MIN)
    assert _KLINE_TTL["4h"] < 4 * 60 and _KLINE_TTL["1d"] < 6 * 60 and _KLINE_TTL["1h"] < 6 * 60
