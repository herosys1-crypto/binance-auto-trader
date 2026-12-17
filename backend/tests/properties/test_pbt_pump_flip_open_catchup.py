"""Fix 567 진입 회차 15분봉 따라잡기 불변식 (Hypothesis) — 두 워커(4H · 가족 1h) 모두.

판정 함수 on_4h_close 는 「포지션이 없으면 마감 봉 종가에 진입」하는 가짜로 바꿔 워커의 순서·커서·요청만 본다(실제 on_15m_bar 사용).
P1 멱등: 같은 자료·같은 now 로 한 번 더 돌면 사건 [] · 상태 그대로 (시작 IDLE·여러 봉 밀림 포함).
P2 정시 == 늦은 1회: 15분마다 돈 결과와 한 번에 몰아 돈 결과의 사건 목록·판정 상태가 같다
    (커서 last15 는 비교에서 뺀다 — 포지션 없는 동안 정시 회차는 15분봉을 받지 않아 커서가 멈춰 있는 것이 정상. 판정 상태·사건은 전부 비교).
P3 요청: 늦은 1회 회차의 15분봉 요청은 진입 뒤 마감 봉이 없으면 0번, 있으면 1번이고 시작 = 첫 진입 시각.
P4 진입 전 15분봉으로 청산하지 않는다: 모든 close 의 t ≥ 그 진입의 entry_t + 15분.
"""
from unittest import mock

import pytest

hyp = pytest.importorskip("hypothesis")
from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from app.services import pump_flip as PF  # noqa: E402
from app.workers import pump_flip_tf_worker as T  # noqa: E402
from app.workers import pump_flip_worker as W  # noqa: E402

M15 = W.M15
WORKERS = {"4h": (W.H4, None), "1h": (T.FAMS["1h"].tf_ms, T.FAMS["1h"])}
# 봉당 결과: 0 = 평범 · 1 = 익절선 터치 · 2 = 손절선 터치 — 평범 쪽을 많이 뽑아 긴 경로도 나오게
BAR = st.sampled_from([0] * 8 + [1, 2])


def _forced(side):
    def f(state, b, p, tf_ms=W.H4):
        if state.get("mode") in ("SHORT", "LONG"):
            return dict(state), []
        e = b[-1]["c"]
        s = {"mode": side, "entry": e, "entry_t": b[-1]["t"] + tf_ms, "sig_t": b[-1]["t"], "last_sig_t": b[-1]["t"],
             "sl": e * (1.1 if side == "SHORT" else 0.9), "tp": e * (0.9 if side == "SHORT" else 1.1)}
        return s, [{"type": "open", "side": side, "price": e, "t": s["entry_t"], "sl": s["sl"], "tp": s["tp"]}]
    return f


def _world(kind, lag, path, side):
    tf, fam = WORKERS[kind]
    nb = 170
    t0 = 1_760_000_000_000 // W.H4 * W.H4
    rows = [[t0 + i * tf, 1.0, 1.01, 0.99, 1.0, 0, t0 + (i + 1) * tf - 1, 0] for i in range(nb)]
    first_entry = t0 + (nb - lag) * tf                  # 밀린 첫 마감 봉(nb-1-lag)의 마감
    up, dn = (1.2, 0.85) if side == "SHORT" else (1.2, 0.85)
    rows15 = []
    for k, kind15 in enumerate(path):
        t = first_entry + k * M15
        h, lo = 1.005, 0.995
        if kind15 == 1:                                 # 익절선 쪽
            lo, h = (dn, 1.005) if side == "SHORT" else (0.995, up)
        elif kind15 == 2:                               # 손절선 쪽
            lo, h = (0.995, up) if side == "SHORT" else (dn, 1.005)
        rows15.append([t, 1.0, h, lo, 1.0, 0, t + M15 - 1, 0])
    last_close = t0 + nb * tf
    st0 = {} if lag == 0 else {"mode": "IDLE", ("last4" if fam is None else "lastb"): t0 + (nb - 2 - lag) * tf, "last15": 0}
    calls = []

    def fetch(sym, iv, n, start=None):
        calls.append((iv, start))
        return rows if iv != "15m" else [r for r in rows15 if start is None or r[0] >= start]

    def run(s, now):
        return (W.process_symbol("XUSDT", s, fetch, now, PF.Params()) if fam is None
                else T.process_symbol("XUSDT", s, fetch, now, PF.Params(), fam))
    return run, st0, first_entry, last_close, calls


def _strip(s):
    return {k: v for k, v in s.items() if k != "last15"}


@settings(max_examples=150, deadline=None)
@given(st.data(), st.sampled_from(sorted(WORKERS)), st.sampled_from(["SHORT", "LONG"]), st.integers(0, 2))
def test_open_run_invariants(data, kind, side, lag):
    tf, _ = WORKERS[kind]
    per = tf // M15                                     # 봉 하나 = 15분봉 per 개
    path = data.draw(st.lists(BAR, min_size=lag * per, max_size=lag * per + per - 1))
    run, st0, first_entry, last_close, calls = _world(kind, lag, path, side)
    now = first_entry + len(path) * M15 + 60_000
    assert now // tf * tf == last_close                 # 마지막 마감 봉 = 자료의 마지막 봉
    with mock.patch.object(PF, "on_4h_close", _forced(side)):
        st1, ev1 = run(dict(st0), now)
        calls1 = list(calls)
        st2, ev2 = run(dict(st1), now)                  # P1
        assert ev2 == [] and st2 == st1
        req15 = [c for c in calls1 if c[0] == "15m"]    # P3
        assert req15 == ([] if not path else [("15m", first_entry)])
        opens = {e["t"]: e for e in ev1 if e["type"] == "open"}
        for e in ev1:                                   # P4
            if e["type"] == "close":
                assert e["entry_t"] in opens and e["t"] >= e["entry_t"] + M15
        s, evs = dict(st0), []                          # P2 정시: 1분 뒤 첫 회차부터 15분마다
        for k in range(len(path) + 1):
            s, ev = run(s, first_entry + k * M15 + 60_000)
            evs.extend(ev)
    assert evs == ev1
    assert _strip(s) == _strip(st1)
