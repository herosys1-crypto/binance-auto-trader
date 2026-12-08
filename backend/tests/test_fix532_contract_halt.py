"""Fix 532 — 거래 정지·계약 크기 변경 대응 (SNXXUSDT 8:1, 2026-12-08)."""
import json
from types import SimpleNamespace

import pytest

from app.services import pump_flip as PF
from app.services import symbol_halt as SH
from tests.test_pump_flip import H4, T0, _bar, pump_series

H = 3_600_000


# ───────── A. 정지 유예 (순수) ─────────
@pytest.mark.parametrize("st", sorted(SH.HALT_STATUSES))
def test_halt_statuses_defer(st):
    assert SH.should_defer_stop(st, None, 0, 6)[0] is True


@pytest.mark.parametrize("st", [None, "TRADING", "CLOSE", "DELIVERED", "SOMETHING_NEW", ""])
def test_other_statuses_old_behavior(st):
    assert SH.should_defer_stop(st, None, 0, 6)[0] is False


def test_timeout_boundary():
    assert SH.should_defer_stop("TRADING_HALT", 0, 6 * H - 1, 6)[0] is True      # 6h 직전 = 아직 유예
    assert SH.should_defer_stop("TRADING_HALT", 0, 6 * H, 6)[0] is False         # 정확히 6h = 옛 동작
    assert SH.should_defer_stop("TRADING_HALT", 10, 5, 6)[0] is False            # 시계 역행 = 유예 안 함
    assert SH.should_defer_stop("TRADING_HALT", 0, 7 * H, "bad")[0] is False     # 이상한 값 = 기본 6h
    assert SH.should_defer_stop("TRADING_HALT", 0, 7 * H, 100)[0] is False       # 범위 밖 = 기본 6h
    assert SH.should_defer_stop("TRADING_HALT", 0, 7 * H, float("nan"))[0] is False
    assert SH.should_defer_stop("TRADING_HALT", 0, 7 * H, 8)[0] is True


class _R:
    def __init__(self, fail=False):
        self.d, self.fail = {}, fail

    def get(self, k):
        if self.fail:
            raise RuntimeError("redis")
        return self.d.get(k)

    def setex(self, k, ttl, v):
        if self.fail:
            raise RuntimeError("redis")
        self.d[k] = v

    def set(self, k, v, nx=False, ex=None):
        if self.fail:
            raise RuntimeError("redis")
        if nx and k in self.d:
            return None
        self.d[k] = v
        return True

    def delete(self, k):
        self.d.pop(k, None)


def _client(status="TRADING_HALT", fail=False):
    calls = []

    def gx():
        calls.append(1)
        if fail:
            raise RuntimeError("net")
        return {"symbols": [{"symbol": "SNXXUSDT", "status": status}, {"symbol": "BTCUSDT", "status": "TRADING"}]}
    return SimpleNamespace(get_exchange_info=gx, calls=calls)


S = SimpleNamespace(id=4568, symbol="SNXXUSDT", side="LONG", status="STAGE4_OPEN")


def test_check_defer_flow_and_event_once_per_hour(monkeypatch):
    monkeypatch.setattr(SH, "_max_hours", lambda db: 6.0)
    r, c = _R(), _client()
    d1 = SH.check_defer(None, c, r, S, now_ms=1_000)
    d2 = SH.check_defer(None, c, r, S, now_ms=2_000)
    assert d1 == (True, "status=TRADING_HALT", True) and d2[0] is True and d2[2] is False   # 이벤트는 1시간에 1번
    assert len(c.calls) == 1                                                                 # 60초 캐시
    assert r.d[SH.DEFER_KEY.format(sid=4568)] == "1000"                                       # 처음 시각 유지
    assert SH.check_defer(None, c, r, S, now_ms=1_000 + 6 * H)[0] is False                # 6시간 지나면 옛 동작
    SH.clear_defer(r, 4568)
    assert SH.DEFER_KEY.format(sid=4568) not in r.d


def test_check_defer_fails_closed_to_old_behavior(monkeypatch):
    monkeypatch.setattr(SH, "_max_hours", lambda db: 6.0)
    assert SH.check_defer(None, _client(), None, S)[0] is False                  # Redis 없음 = 6h 상한 못 지킴 → 옛 동작
    assert SH.check_defer(None, _client(fail=True), _R(), S)[0] is False         # exchangeInfo 실패
    assert SH.check_defer(None, _client("TRADING"), _R(), S)[0] is False
    assert SH.check_defer(None, _client(), _R(fail=True), S)[0] is False         # Redis 쓰기 실패
    assert SH.check_defer(None, None, _R(), S)[0] is False                       # 예외도 삼킨다


class _RGetFails(_R):
    def get(self, k):
        if k.startswith("halt_defer:"):
            raise RuntimeError("redis get")
        return super().get(k)


def test_defer_start_never_overwritten_and_get_failure(monkeypatch):
    """시작 시각 읽기 실패 → 유예 안 함 · 시작 시각은 덮어쓰지 않는다(무한 유예 방지)."""
    monkeypatch.setattr(SH, "_max_hours", lambda db: 6.0)
    assert SH.check_defer(None, _client(), _RGetFails(), S)[0] is False
    r = _R()
    SH.check_defer(None, _client(), r, S, now_ms=1_000)
    for t in range(1, 7):
        SH.check_defer(None, _client(), r, S, now_ms=1_000 + t * H - 1)
    assert r.d[SH.DEFER_KEY.format(sid=4568)] == "1000"
    assert SH.check_defer(None, _client(), r, S, now_ms=1_000 + 6 * H)[0] is False


def test_non_halt_does_not_create_start_key(monkeypatch):
    monkeypatch.setattr(SH, "_max_hours", lambda db: 6.0)
    r = _R()
    SH.check_defer(None, _client("TRADING"), r, S, now_ms=1_000)
    assert SH.DEFER_KEY.format(sid=4568) not in r.d
    r.d[SH.DEFER_KEY.format(sid=4568)] = "1"                                   # 지난 정지의 낡은 시각
    SH.check_defer(None, _client("TRADING"), r, S, now_ms=2 * H)
    assert SH.DEFER_KEY.format(sid=4568) not in r.d                            # 거래 재개 확인 = 지운다
    r.d[SH.DEFER_KEY.format(sid=4568)] = "1"
    r.d.pop(SH.STATUS_CACHE_KEY, None)                                         # 60초 캐시 비움
    SH.check_defer(None, _client(fail=True), r, S, now_ms=2 * H)
    assert SH.DEFER_KEY.format(sid=4568) in r.d                                # 조회 실패 = 건드리지 않음


def test_reconcile_wiring():
    import pathlib
    src = (pathlib.Path(__file__).resolve().parents[1] / "app" / "workers" / "reconcile_worker.py").read_text(encoding="utf-8")
    assert src.count("_halt_defer(db, client, _redis, strategy,") == 2
    # 유예 판단은 Fix 513 외부 청산 손익 기록·주문 취소·STOPPED 보다 먼저
    i_np = src.index('_halt_defer(db, client, _redis, strategy, "no_position")')
    assert i_np < src.index("_record_external_close(db, client, strategy)", i_np)
    i_fl = src.index('_halt_defer(db, client, _redis, strategy, "flat")')
    assert i_fl < src.index("client.cancel_all_orders(symbol=strategy.symbol)", i_fl)
    assert 'if not _is_stopping and _halt_defer' in src                            # STOPPING(우리 청산)은 옛 동작


# ───────── B. 가격 불연속 ─────────
def _merge_series():
    """SNXX 모양: 2.06 근처에서 소폭 등락 60봉 → 8배 단위 변경(시가 16.5) → 16.5 근처 봉 + 마지막 음봉."""
    bars, px = [], 2.06
    for i in range(60):
        w = 0.004 * (1 if i % 2 else -1)
        bars.append(_bar(i, px, px * 1.004, px * 0.996, px * (1 + w)))
        px = bars[-1]["c"]
    px *= 8
    for k in range(6):
        o = px
        px *= 1.01
        bars.append(_bar(len(bars), o, px * 1.005, o * 0.995, px))
    o = px
    bars.append(_bar(len(bars), o, o * 1.002, o * 0.97, o * 0.975))
    return bars


def test_merge_gap_gives_no_signal_but_old_rule_would():
    b = PF.indicators(_merge_series())
    i = len(b) - 1
    assert not PF.is_peak_signal(b, i, PF.Params())
    old = PF.Params.from_dict({"max_gap": 0})
    assert old.max_gap == 0.0
    assert PF.is_peak_signal(b, i, old)            # 옛 규칙이면 가짜 신호 (사건 재현)
    assert PF.near_signal(b[:-1], PF.Params())["gap"] is True


def test_real_pump_still_signals():
    b = PF.indicators(pump_series())
    assert PF.is_peak_signal(b, len(b) - 1, PF.Params())
    assert PF.near_signal(b[:-1], PF.Params())["gap"] is False


def test_prior_pump_ignores_gap_pairs():
    bars = _merge_series()
    for k in range(80):                                         # 단위 변경 뒤 오래 평평
        px = bars[-1]["c"]
        bars.append(_bar(len(bars), px, px * 1.002, px * 0.998, px))
    b = PF.indicators(bars)
    i = len(b) - 1
    assert PF.had_prior_pump(b, i, PF.Params.from_dict({"max_gap": 0}))
    assert not PF.had_prior_pump(b, i, PF.Params())


def test_params_max_gap_bounds():
    assert PF.Params().max_gap == 0.5
    assert PF.Params.from_dict({"max_gap": 9}).max_gap == 0.5
    assert PF.Params.from_dict({"max_gap": "nan"}).max_gap == 0.5
    assert PF.Params.from_dict({"max_gap": 1.5}).max_gap == 1.5
    assert PF.gap_in([{"o": 1, "c": 1}, {"o": 1.6, "c": 1.6}], 0, 1, 0.5) is True
    assert PF.gap_in([{"o": 1, "c": 1}, {"o": 1.5, "c": 1.5}], 0, 1, 0.5) is False   # 정확히 50% 는 불연속 아님
    assert PF.gap_in([{"o": 1, "c": 1}, {"o": 0.3, "c": 0.3}], 0, 1, 0.5) is True    # 아래로도
