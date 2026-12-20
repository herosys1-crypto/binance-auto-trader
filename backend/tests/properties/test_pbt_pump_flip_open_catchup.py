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
    rows.append([last_close, 1.0, 1.0, 1.0, 1.0, 0, last_close + tf - 1, 0])      # 진행 중 봉 — 있어야 마지막 마감 봉이 확정(Fix 582)
    calls, keep, clock, partial = [], [None], [0], [False]

    def fetch(sym, iv, n, start=None):
        calls.append((iv, start))
        if iv != "15m":
            if partial[0]:                              # 마감 직전에 만들어진 응답 = 진행 중 봉 없음 · 마지막 봉 종가가 덜 찬 값(Fix 582)
                old = [list(r) for r in rows if r[0] < clock[0] // tf * tf]
                old[-1][4] = 1.07
                return old
            return rows
        form = clock[0] // M15 * M15                    # 진짜 응답처럼 마감된 봉 + 진행 중 봉
        out = [list(r) for r in rows15 if r[0] < form] + [[form, 1.0, 1.0, 1.0, 1.0, 0, form + M15 - 1, 0]]
        out = [r for r in out if (start is None or r[0] >= start) and (keep[0] is None or keep[0](r[0]))]
        if out and out[-1][0] < form:                   # 묵은 응답의 마지막 봉 = 만들어지던 중의 값(손절·익절선에 아직 안 닿음)
            out[-1][2:5] = [1.0, 1.0, 1.0]
        return out

    def run(s, now, keep15=None):                       # keep15 = 응답에 남길 15분봉 시각 조건(Fix 579 묵은 응답)
        keep[0], clock[0] = keep15, now
        return (W.process_symbol("XUSDT", s, fetch, now, PF.Params()) if fam is None
                else T.process_symbol("XUSDT", s, fetch, now, PF.Params(), fam))
    run.partial = partial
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


@settings(max_examples=150, deadline=None)
@given(st.data(), st.sampled_from(sorted(WORKERS)), st.sampled_from(["SHORT", "LONG"]), st.integers(0, 2), st.lists(st.booleans(), max_size=6))
def test_15m_failures_only_delay_never_change_result(data, kind, side, lag, fails):
    """P5 (Fix 576): 15분봉 요청이 몇 번 실패하든, 이어 돈 사건 전체와 마지막 상태는 실패 없는 1회와 같다.
    첫 회차는 실패해도 첫 진입을 반드시 낸다(진입 기록이 밀리지 않는다)."""
    per = WORKERS[kind][0] // M15
    path = data.draw(st.lists(BAR, min_size=lag * per, max_size=lag * per + per - 1))
    run, st0, first_entry, _, _ = _world(kind, lag, path, side)
    now = first_entry + len(path) * M15 + 60_000
    real, plan = W._rows_to_bars, iter(fails)

    def flaky(rows, iv, n):
        if iv == M15 and next(plan, False):
            raise RuntimeError("15m")
        return real(rows, iv, n)
    with mock.patch.object(PF, "on_4h_close", _forced(side)):
        whole, evw = run(dict(st0), now)
        s, evs = dict(st0), []
        with mock.patch.object(W, "_rows_to_bars", flaky):
            for k in range(len(fails) + 2):
                try:
                    s, ev = run(dict(s), now)
                except RuntimeError:                    # 이미 포지션이 있던 회차의 실패 = 상태 그대로
                    assert k > 0
                    continue
                evs.extend(ev)
                assert evs[0]["type"] == "open" and evs[0]["t"] == first_entry
    assert [{a: b for a, b in e.items() if a != "unchecked15"} for e in evs] == evw
    assert s == whole


@settings(max_examples=150, deadline=None)
@given(st.data(), st.sampled_from(sorted(WORKERS)), st.sampled_from(["SHORT", "LONG"]), st.integers(0, 2))
def test_15m_failures_with_time_passing(data, kind, side, lag):
    """P6 (Fix 576): 실제처럼 15분씩 시간이 흐르며 무작위로 실패해도(새 마감 봉이 끼어도) 마지막에 이어진 사건은 실패 없는 늦은 1회와 같다."""
    per = WORKERS[kind][0] // M15
    path = data.draw(st.lists(BAR, min_size=lag * per, max_size=lag * per + per - 1))
    k0 = data.draw(st.integers(0, len(path)))               # 첫 회차가 얼마나 늦었나
    fails = data.draw(st.lists(st.booleans(), min_size=len(path) - k0, max_size=len(path) - k0)) + [False]   # 마지막 회차는 성공
    run, st0, first_entry, _, _ = _world(kind, lag, path, side)
    real, bad = W._rows_to_bars, [False]

    def flaky(rows, iv, n):
        if iv == M15 and bad[0]:
            raise RuntimeError("15m")
        return real(rows, iv, n)
    with mock.patch.object(PF, "on_4h_close", _forced(side)), mock.patch.object(W, "_rows_to_bars", flaky):
        whole, evw = run(dict(st0), first_entry + len(path) * M15 + 60_000)
        s, evs = dict(st0), []
        # 밀린 시작(lag>0)이면 첫 마감부터 있던 자료를 그대로 쓴다 — now 가 늦을수록 더 많은 마감 봉이 한꺼번에 보인다
        for n, k in enumerate(range(k0, len(path) + 1)):
            bad[0] = fails[n]
            try:
                s, ev = run(dict(s), first_entry + k * M15 + 60_000)
            except RuntimeError:
                assert n > 0
                continue
            evs.extend(ev)
            assert evs[0]["type"] == "open" and evs[0]["t"] == first_entry
            assert all(e.get("unchecked15") is None or (fails[n] and e["type"] == "open") for e in ev)       # 성공한 회차엔 표시가 없다
    assert [{a: b for a, b in e.items() if a != "unchecked15"} for e in evs] == evw
    assert _strip(s) == _strip(whole)


def _spans(data, n, longest):
    """회차 n 개 중 이어진 구간들만 True (마지막 회차는 늘 False) — 봉 마감을 여러 번 넘기는 긴 묵음도 자주 나오게."""
    out = [False] * n
    for a, ln in data.draw(st.lists(st.tuples(st.integers(0, n - 1), st.integers(1, longest)), max_size=3)):
        for x in range(a, min(a + ln, n - 1)):
            out[x] = True
    return out


@settings(max_examples=200, deadline=None)
@given(st.data(), st.sampled_from(sorted(WORKERS)), st.sampled_from(["SHORT", "LONG"]), st.integers(0, 3))
def test_stale_bar_responses_never_change_result(data, kind, side, lag):
    """P7 (Fix 577·582): 15분마다 도는 동안 마감 봉(4H·1h) 응답이 길게 묵고(최신 마감 봉이 빠지거나, 마감 직전의 덜 찬 값) · 15분봉 요청이 실패하고 · 회차가 빠져도
    ① 마지막에 이어진 사건·상태는 자료가 다 온 1회와 같다(보유 중이던 시각의 진입도, 건너뛴 청산도 없다)
    ② 이미 보유 중이던 포지션의 청산은 미뤄지지 않는다 — 15분봉을 받은 그 회차에 나온다(묵은 회차여도)."""
    tf = WORKERS[kind][0]
    per = tf // M15
    path = data.draw(st.lists(BAR, min_size=lag * per, max_size=lag * per + per - 1))
    n = len(path) + 1
    stale, fails, down = _spans(data, n, 2 * per + 2), _spans(data, n, 3), _spans(data, n, per + 2)
    run, st0, first_entry, _, _ = _world(kind, lag, path, side)
    real, k = W._rows_to_bars, [n - 1]
    unfinished = data.draw(st.booleans())                   # 묵은 응답의 모양: 덜 찬 마지막 봉 / 마지막 봉 없음

    def flaky(rows, iv, now):
        if iv == M15 and fails[k[0]]:
            raise RuntimeError("15m")
        out = real(rows, iv, now)
        return out[:-1] if iv == tf and stale[k[0]] and not unfinished else out
    with mock.patch.object(PF, "on_4h_close", _forced(side)), mock.patch.object(W, "_rows_to_bars", flaky):
        whole, evw = run(dict(st0), first_entry + len(path) * M15 + 60_000)
        s, evs, seen = dict(st0), [], first_entry           # seen = 보유 중 15분봉을 마지막으로 다 본 시각
        for k[0] in range(n):
            if down[k[0]]:
                continue
            run.partial[0] = unfinished and stale[k[0]]
            held = s.get("entry_t") if s.get("mode") in ("SHORT", "LONG") else None
            try:
                s, ev = run(dict(s), first_entry + k[0] * M15 + 60_000)
            except RuntimeError:
                continue
            for e in ev:
                if e["type"] == "close" and e["entry_t"] == held:
                    assert e["t"] > seen                     # ② 앞 회차가 이미 본 구간의 청산이 뒤늦게 나오지 않는다
            evs.extend(ev)
            if s.get("mode") in ("SHORT", "LONG"):
                seen = s["entry_t"] if any(e.get("unchecked15") for e in ev) else first_entry + k[0] * M15
    assert [{a: b for a, b in e.items() if a != "unchecked15"} for e in evs] == evw
    assert _strip(s) == _strip(whole)


@settings(max_examples=200, deadline=None)
@given(st.data(), st.sampled_from(sorted(WORKERS)), st.sampled_from(["SHORT", "LONG"]), st.integers(0, 3))
def test_stale_15m_responses_never_change_result(data, kind, side, lag):
    """P8 (Fix 579): 15분봉 응답이 오류 없이 묵어도(끝 봉 몇 개 또는 전부 빠짐 · 마지막 봉은 덜 찬 값) · 마감 봉도 묵고 · 회차가 빠져도
    ① 마지막에 이어진 사건·상태는 자료가 다 온 1회와 같다 ② 최신 15분봉을 못 본 회차의 진입엔 unchecked15 가 붙고, 본 회차엔 없다."""
    per = WORKERS[kind][0] // M15
    tf = WORKERS[kind][0]
    path = data.draw(st.lists(BAR, min_size=lag * per, max_size=lag * per + per - 1))
    n = len(path) + 1
    stale15, stale, down = _spans(data, n, per + 2), _spans(data, n, per + 2), _spans(data, n, per + 2)
    cut = data.draw(st.sampled_from([0, 1, 2, per, 10_000]))
    gaps = data.draw(st.sets(st.integers(0, max(0, len(path) - 1)), max_size=4))      # 거래소에 아예 없는 봉 — 양쪽에 똑같이 없다
    run, st0, first_entry, _, _ = _world(kind, lag, path, side)
    real, k = W._rows_to_bars, [n - 1]

    def flaky(rows, iv, now):
        out = real(rows, iv, now)
        return out[:-1] if iv == tf and stale[k[0]] else out

    def run_cut(s, now):
        """묵은 15분봉 = 진행 중 봉과, 마감돼 있어야 할 봉 중 끝 cut 개가 응답에 없다(cut 0 = 진행 중 봉만 없음 · 마지막 봉은 덜 찬 값)."""
        edge = now // M15 * M15 - cut * M15
        return run(s, now, lambda t: there(t) and (t < edge or not stale15[k[0]]))

    def there(t):                                        # 진행 중 봉은 늘 있다
        return (t - first_entry) // M15 not in gaps or t == first_entry + k[0] * M15
    with mock.patch.object(PF, "on_4h_close", _forced(side)), mock.patch.object(W, "_rows_to_bars", flaky):
        whole, evw = run(dict(st0), first_entry + len(path) * M15 + 60_000, there)
        s, evs = dict(st0), []
        for k[0] in range(n):
            if down[k[0]]:
                continue
            now = first_entry + k[0] * M15 + 60_000
            s, ev = run_cut(dict(s), now)
            for e in ev:
                if e["type"] == "open":
                    assert bool(e.get("unchecked15")) == (stale15[k[0]] and now >= e["t"] + M15)         # ②
            evs.extend(ev)
    assert [{a: b for a, b in e.items() if a != "unchecked15"} for e in evs] == evw
    assert _strip(s) == _strip(whole)
