"""Fix 577: 마감 봉(4H·1h) 응답이 묵은 회차에 15분봉으로 청산된 뒤 — 밀린 마감 봉을 「보유 중이었다」로 다시 본다."""
from unittest import mock

import pytest

pytest.importorskip("hypothesis")
from app.services import pump_flip as PF  # noqa: E402
from app.workers import pump_flip_tf_worker as T  # noqa: E402
from app.workers import pump_flip_worker as W  # noqa: E402
from tests.properties.test_pbt_pump_flip_open_catchup import M15, WORKERS, _forced, _strip, _world  # noqa: E402

KINDS = sorted(WORKERS)


def _rounds(kind, lag, path, side, rounds):
    """rounds = [(경과 15분봉 수, 마감 봉 응답이 묵었나)] 순서로 돈다. 반환 (회차별 사건, 마지막 상태, 첫 진입, 요청 기록, 마지막 시각 1회의 (상태, 사건))."""
    tf, fam = WORKERS[kind]
    run, st0, first, _, calls = _world(kind, lag, path, side)
    real, stale = W._rows_to_bars, [False]

    def rows(r, iv, now):
        out = real(r, iv, now)
        return out[:-1] if iv == tf and stale[0] else out
    out, s = [], dict(st0)
    with mock.patch.object(PF, "on_4h_close", _forced(side)), mock.patch.object(W, "_rows_to_bars", rows):
        for k, stale[0] in rounds:
            n0 = len(calls)
            s, ev = run(dict(s), first + k * M15 + 60_000)
            out.append((ev, calls[n0:]))
        stale[0] = False
        whole = run(dict(st0), first + rounds[-1][0] * M15 + 60_000)
    return out, s, first, whole


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("side", ["SHORT", "LONG"])
def test_exit_during_stale_bars_is_prompt_and_no_entry_while_held(kind, side):
    """진입 → 다음 마감 봉이 묵은 채 2칸 뒤 손절 → 자료가 오면: 묵은 봉 시각의 진입은 없고(그땐 보유 중), 청산은 미뤄지지 않는다."""
    per = WORKERS[kind][0] // M15
    path = [0] * per + [0, 2, 0]                              # 두 번째 마감(per) 뒤 1칸 지나 손절
    out, s, first, whole = _rounds(kind, 1, path, side, [(0, False), (per + 2, True), (per + 3, False)])
    assert [e["type"] for e in out[0][0]] == ["open"]
    assert [(e["type"], e["t"]) for e in out[1][0]] == [("close", first + (per + 2) * M15)]        # 묵은 회차에도 청산은 바로
    assert out[2][0] == []                                    # 예전: 보유 중이던 첫 마감 시각에 새로 진입했다
    assert _strip(s) == _strip(whole[0])


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("side", ["SHORT", "LONG"])
def test_reentry_after_stale_exit_sees_every_later_15m_bar(kind, side):
    """묵은 동안 첫 마감 전에 손절 → 자료가 오면 그 마감에서 재진입하고, 커서가 앞서 있어도 재진입 뒤 15분봉을 빠짐없이 본다."""
    per = WORKERS[kind][0] // M15
    path = [2] + [0] * (per - 1) + [1, 0]                     # 첫 봉 손절 · 재진입(per) 직후 익절
    out, s, first, whole = _rounds(kind, 1, path, side, [(0, False), (per + 1, True), (per + 2, False)])
    evs = [e for ev, _ in out for e in ev]
    assert evs == whole[1] and _strip(s) == _strip(whole[0])
    assert [(e["type"], e["t"]) for e in out[2][0]] == [("open", first + per * M15), ("close", first + (per + 1) * M15)]
    assert [c for c in out[2][1] if c[0] == "15m"] == [("15m", first + per * M15)]                 # 요청은 한 번, 재진입 시각부터


def _held(kind, lag, hits, stale):
    """보유 중 상태에서 시작해 마감 봉 lag 개가 밀린 회차 (다른 세션의 재현 시험을 옮김). stale = 첫 회차 마감 봉 응답에 최신 봉이 빠짐."""
    fam = None if kind == "4h" else T.FAMS[kind]
    tf, key = (W.H4, "last4") if fam is None else (fam.tf_ms, "lastb")
    t0 = 1_760_000_000_000 // T.D1 * T.D1                     # 일봉 경계에 맞춘다
    entry_t = t0 + (170 - lag) * tf
    rows = [[t0 + i * tf, 1.0, 1.01, 0.99, 1.0, 0, 0, 0] for i in range(171)]      # 끝 = 진행 중 봉 — 있어야 마지막 마감 봉이 확정(Fix 582)
    r15 = [[entry_t + k * M15, 1.0, 1.2 if k in hits else 1.005, 0.995, 1.0, 0, 0, 0] for k in range(lag * tf // M15)]
    s = {"mode": "SHORT", "entry": 1.0, "entry_t": entry_t, "sig_t": entry_t - tf, "last_sig_t": entry_t - tf, "sl": 1.1, "tp": 0.9,
         key: entry_t - tf, "last15": entry_t - M15}
    evs, now = [], t0 + 170 * tf + 60_000
    with mock.patch.object(PF, "on_4h_close", _forced("SHORT")):
        for cut in (stale, False, False):
            def fetch(sym, iv, n, start=None):
                return (rows[:-2] if cut else rows) if iv != "15m" else [r for r in r15 if start is None or r[0] >= start]
            s, ev = (W.process_symbol("XUSDT", s, fetch, now, PF.Params()) if fam is None
                     else T.process_symbol("XUSDT", s, fetch, now, PF.Params(), fam))
            evs += ev
    return evs, _strip(s)


@pytest.mark.parametrize("kind,per", [("4h", 16), ("4hx", 16), ("1h", 4), ("1d", 96)])
@pytest.mark.parametrize("lag", [2, 3, 10])
def test_held_position_stale_equals_fresh_all_families(kind, per, lag):
    n = lag * per
    for hits in ({0}, {per - 1}, {per}, {0, per + 1}, {per + 1, n - 1}, {n - 1}, {0, per + 1, n - 2}):
        assert _held(kind, lag, hits, True) == _held(kind, lag, hits, False), hits


@pytest.mark.parametrize("kind", KINDS)
def test_two_bars_behind_after_stale_exit(kind):
    """묵음이 마감을 두 번 넘긴 뒤 자료가 옴: 첫 밀린 마감 재진입 직후 익절 → 다음 마감 재진입까지 정상과 같다."""
    per = WORKERS[kind][0] // M15
    path = [2] + [0] * (per - 1) + [1] + [0] * (per - 1)
    out, s, _, whole = _rounds(kind, 2, path, "SHORT", [(0, False), (per + 1, True), (2 * per, False)])
    assert [e for ev, _ in out for e in ev] == whole[1] and _strip(s) == _strip(whole[0])


@pytest.mark.parametrize("kind", KINDS)
def test_watch_with_cursor_ahead_requests_from_first_missed_close(kind):
    """감시(WATCH) 중 두 봉 밀림 + 15분봉 커서가 앞선 상태(정상 흐름에선 안 생김 · 방어): 첫 밀린 마감부터 한 번에 받는다."""
    per = WORKERS[kind][0] // M15
    path = [1] + [0] * (2 * per - 1)
    run, st0, first, _, calls = _world(kind, 2, path, "SHORT")
    now = first + 2 * per * M15 - M15 + 60_000
    with mock.patch.object(PF, "on_4h_close", _forced("SHORT")):
        good, evw = run(dict(st0), now)
        calls.clear()
        s, ev = run({**st0, "mode": "WATCH", "last15": first + 3 * M15}, now)
    assert ev == evw and _strip(s) == _strip(good)
    assert [c for c in calls if c[0] == "15m"] == [("15m", first)]
