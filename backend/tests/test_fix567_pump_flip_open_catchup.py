"""Fix 567: 급등 정점 워커가 한 회차에 새로 진입하면, 진입 뒤 이미 마감된 15분봉으로 같은 회차에 청산 판정한다.

전에는 회차 시작 때 포지션이 없으면 15분봉을 받지 않아(need15 False), 진입 뒤 마감된 15분봉이 다음 회차로 밀렸다.
→ 같은 자료로 두 번 돌리면 상태가 달라졌고(I5 멱등 위반 · 2026-12-17 속성 시험이 찾음), 이미 손절·익절됐어야 할
그림자 행이 한 회차 OPEN 으로 남아 실주문 「바로 진입」 갈래(Fix 565 · 그림자 행을 쫓음)가 쫓을 수 있었다.
판정 함수(on_4h_close)는 진입을 강제하는 가짜로 바꿔 워커의 순서만 본다.
"""
from unittest import mock

from app.services import pump_flip as PF
from app.workers import pump_flip_tf_worker as T
from app.workers import pump_flip_worker as W

H4 = W.H4
M15 = W.M15
T0 = 1_760_000_000_000 // H4 * H4


def _forced_open(state, b, p, tf_ms=H4):
    """마지막 마감 봉 종가에 SHORT 진입(손절 +10% · 익절 −5%) — 이미 포지션이면 그대로."""
    if state.get("mode") in ("SHORT", "LONG"):
        return dict(state), []
    x = b[-1]
    e = x["c"]
    st = {"mode": "SHORT", "entry": e, "entry_t": x["t"] + tf_ms, "sl": e * 1.10, "tp": e * 0.95,
          "sig_t": x["t"], "last_sig_t": x["t"]}
    return st, [{"type": "open", "side": "SHORT", "price": e, "t": st["entry_t"], "sl": st["sl"], "tp": st["tp"]}]


def _world(n15, tp_hit_at=None, tf=H4, nbars=60):
    rows = [[T0 + i * tf, 1.0, 1.01, 0.99, 1.0, 0, T0 + (i + 1) * tf - 1, 0] for i in range(nbars + 1)]      # 끝 = 진행 중 봉 — 있어야 마지막 마감 봉이 확정(Fix 582)
    close_t = T0 + nbars * tf                       # 마지막 마감 봉의 마감 = 진입 시각
    rows15 = []
    for k in range(n15):
        t = close_t + k * M15
        lo = 0.94 if k == tp_hit_at else 0.995       # 익절선 0.95 아래로 내려간 봉
        rows15.append([t, 1.0, 1.005, lo, 1.0, 0, t + M15 - 1, 0])
    rows15.append([close_t + n15 * M15, 1.0, 1.0, 1.0, 1.0, 0, close_t + (n15 + 1) * M15 - 1, 0])      # 진행 중 봉 — 있어야 다 온 응답(Fix 579)
    calls = []

    def fetch(sym, iv, n, start=None):
        calls.append((iv, start))
        if iv == "15m":
            return [r for r in rows15 if start is None or r[0] >= start]
        return rows
    now = close_t + n15 * M15 + 60_000
    return fetch, now, calls, close_t


def _run(fetch, now, st=None):
    return W.process_symbol("XUSDT", st or {}, fetch, now, PF.Params())


def test_open_then_exit_in_same_run():
    fetch, now, calls, close_t = _world(n15=6, tp_hit_at=2)
    with mock.patch.object(PF, "on_4h_close", _forced_open):
        st1, ev1 = _run(fetch, now)
        assert [e["type"] for e in ev1] == ["open", "close"]
        assert ev1[1]["why"] == "익절" and ev1[1]["t"] == close_t + 3 * M15
        assert st1.get("mode") not in ("SHORT", "LONG")
        assert st1["last15"] == close_t + 5 * M15     # 마감된 15분봉 끝까지 봤다
        st2, ev2 = _run(fetch, now, dict(st1))
    assert ev2 == [] and st2 == st1


def test_open_without_exit_is_idempotent():
    fetch, now, calls, close_t = _world(n15=4)
    with mock.patch.object(PF, "on_4h_close", _forced_open):
        st1, ev1 = _run(fetch, now)
        assert [e["type"] for e in ev1] == ["open"] and st1["mode"] == "SHORT"
        assert st1["last15"] == close_t + 3 * M15
        st2, ev2 = _run(fetch, now, dict(st1))
    assert ev2 == [] and st2 == st1


def test_open_with_no_closed_15m_bar_makes_no_15m_request():
    """정상 회차(4H 마감 1분 뒤)는 진입 뒤 마감된 15분봉이 없다 — 요청 무게를 늘리지 않는다."""
    fetch, now, calls, close_t = _world(n15=0)
    with mock.patch.object(PF, "on_4h_close", _forced_open):
        st1, ev1 = _run(fetch, now)
    assert [e["type"] for e in ev1] == ["open"]
    assert [c for c in calls if c[0] == "15m"] == []
    assert st1["last15"] == close_t - M15


def test_15m_request_starts_at_entry():
    fetch, now, calls, close_t = _world(n15=3)
    with mock.patch.object(PF, "on_4h_close", _forced_open):
        _run(fetch, now)
    assert [c for c in calls if c[0] == "15m"] == [("15m", close_t)]


def test_tf_worker_same_rule():
    fam = T.FAMS["1h"]
    fetch, now, calls, close_t = _world(n15=3, tp_hit_at=1, tf=fam.tf_ms, nbars=160)   # 1시간 안(4개면 다음 봉 마감)
    with mock.patch.object(PF, "on_4h_close", _forced_open):
        st1, ev1 = T.process_symbol("XUSDT", {}, fetch, now, PF.Params(), fam)
        assert [e["type"] for e in ev1] == ["open", "close"] and ev1[1]["why"] == "익절"
        st2, ev2 = T.process_symbol("XUSDT", dict(st1), fetch, now, PF.Params(), fam)
    assert ev2 == [] and st2 == st1
    assert [c for c in calls if c[0] == "15m"][0] == ("15m", close_t)      # 가족 워커도 진입 시각부터


def test_tf_worker_no_15m_request_without_closed_bar():
    fam = T.FAMS["1h"]
    fetch, now, calls, close_t = _world(n15=0, tf=fam.tf_ms, nbars=160)
    with mock.patch.object(PF, "on_4h_close", _forced_open):
        st1, ev1 = T.process_symbol("XUSDT", {}, fetch, now, PF.Params(), fam)
    assert [e["type"] for e in ev1] == ["open"] and [c for c in calls if c[0] == "15m"] == []


def test_multi_bar_catchup_exit_then_reentry_in_order():
    """감사 지적(Claude): IDLE 에서 4H 여러 봉을 따라잡다 앞 봉에서 진입하면, 그 뒤 15분봉 청산을 다음 4H 마감 판정 전에
    봐야 한다 — 익절로 끝난 뒤 다음 4H 마감에서 다시 진입하는 것을 놓치지 않는다."""
    n = 60
    rows = [[T0 + i * H4, 1.0, 1.01, 0.99, 1.0, 0, T0 + (i + 1) * H4 - 1, 0] for i in range(n + 1)]      # 끝 = 진행 중 봉 — 있어야 마지막 마감 봉이 확정(Fix 582)
    e1 = T0 + (n - 2) * H4                              # 봉 n-3 마감 = 첫 진입 시각
    rows15 = []
    for k in range(32):                                 # e1 ~ 마지막 4H 마감까지 15분봉 32개
        t = e1 + k * M15
        rows15.append([t, 1.0, 1.005, 0.94 if k == 2 else 0.995, 1.0, 0, t + M15 - 1, 0])
    now = T0 + n * H4 + 60_000                          # 마지막 4H 마감 1분 뒤
    calls = []

    def fetch(sym, iv, lim, start=None):
        calls.append((iv, start))
        return rows if iv == "4h" else [r for r in rows15 if start is None or r[0] >= start]
    st0 = {"mode": "IDLE", "last4": T0 + (n - 4) * H4, "last15": 0}    # 4H 3봉 밀림
    with mock.patch.object(PF, "on_4h_close", _forced_open):
        st1, ev1 = W.process_symbol("XUSDT", st0, fetch, now, PF.Params())
        calls1 = list(calls)
        st2, ev2 = W.process_symbol("XUSDT", dict(st1), fetch, now, PF.Params())
    assert [e["type"] for e in ev1] == ["open", "close", "open"]
    assert ev1[0]["t"] == e1 and ev1[1]["t"] == e1 + 3 * M15 and ev1[2]["t"] == e1 + H4
    assert calls1 == [("4h", None), ("15m", e1)]       # 첫 회차: 4H 1번 + 15분봉 1번(진입 시각부터) — 재진입 때 다시 받지 않는다
    assert ev2 == [] and st2 == st1


def test_4hx_live_skips_entry_already_closed_in_same_run(monkeypatch):
    """Gemini 심판: 같은 회차에 진입 뒤 15분봉에서 이미 손절·익절로 끝난 그림자 진입은 4hx 실주문이 쫓지 않는다.
    청산 사건이 없는 진입은 전과 같이 주문 경로로 간다."""
    from app.services import pump_flip_live as L
    from tests.test_fix509_pump_flip_tf import _env
    now = 1_760_000_000_000
    calls, opened = [], []
    r, _rec = _env(monkeypatch, now, {}, calls, mode="on")
    t = now - 20 * 60_000
    op = {"type": "open", "side": "SHORT", "price": 100.0, "sl": 120.0, "tp": 87.5, "t": t, "sig_t": 0}
    cl = {"type": "close", "side": "SHORT", "entry": 100.0, "price": 87.5, "t": t + M15, "why": "익절", "roi": 25.0, "entry_t": t, "sig_t": 0}
    evs = [op, cl]
    r.set("pumpflip:arm:XUSDT", "1")
    monkeypatch.setattr(T, "process_symbol", lambda sym, st, fetch, now, p, fam: (st, list(evs)))
    monkeypatch.setattr(W, "_last_price", lambda bc, sym: 100.0)
    monkeypatch.setattr(L, "open_live", lambda db, sym, e, live, price_now=None, fam=None: opened.append(sym) or (True, "#1"))
    monkeypatch.setattr(L, "live_params", lambda db, fam=L.FAM_4H: {"ok": fam.key == "pumpflip4hx", "why": ""})
    T.run_family("4hx")
    assert opened == []
    evs[:] = [op]                                       # 청산 없는 진입은 그대로 주문 경로
    r.delete("pumpflip4hx:state:XUSDT")
    T.run_family("4hx")
    assert opened == ["XUSDT"]
