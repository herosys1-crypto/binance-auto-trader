"""⏸ Fix 532 (2026-12-09) — 거래 정지·계약 크기 변경 중에는 「외부 청산」 확정을 미룬다.

사건(12/08 SNXXUSDT): 바이낸스가 계약 크기를 8:1 로 바꾸며 거래를 ~15분 멈추고 포지션을 정산·재개설했다.
  reconcile 이 그 순간 positionAmt=0 을 보고 #4568 을 STOPPED → 곧 새 포지션(852.97@16.501)이 생겨
  「주인 없는 포지션」 → 계정 #1 Kill-Switch(신규 주문 전부 차단). 수동 복구해야 했다.

규칙 (이 모듈이 유일한 진실):
  · 유예 = 거래소 exchangeInfo 의 종목 status 가 정지 계열(HALT_STATUSES)이고, 처음 유예한 뒤 max_hours 안일 때만.
  · status 조회 실패(None)·TRADING·CLOSE·DELIVERED(진짜 상장 폐지 정산)·모르는 값 → 유예 안 함 = 옛 동작.
  · 유예하는 사이클은 아무것도 바꾸지 않는다(주문 취소·STOPPED·외부 청산 손익 기록 모두 안 함) — 거래가 재개되면
    reconcile 이 평소처럼 새 수량·평단을 거래소에서 이어받는다(실현 손익은 realized_pnl_sync 1분이 거래소 체결로 맞춤).
  · max_hours = system_settings `reconcile_halt_defer_hours` (기본 6, 0.5~48 밖이면 기본) — 값은 Claude가 정함.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

HALT_STATUSES = frozenset({"TRADING_HALT", "PRE_SETTLE", "SETTLING", "PENDING_TRADING", "BREAK"})
DEFAULT_MAX_HOURS = 6.0
_BOUNDS = (0.5, 48.0)
STATUS_CACHE_KEY = "exinfo:status_map"
STATUS_CACHE_TTL = 60
DEFER_KEY = "halt_defer:{sid}"
DEFER_KEY_TTL = 7 * 86_400
EVENT_KEY = "halt_defer_ev:{sid}"
EVENT_KEY_TTL = 3_600


def should_defer_stop(status: Optional[str], first_seen_ms: Optional[int], now_ms: int, max_hours: float) -> tuple[bool, str]:
    """(유예할까, 이유). 순수 함수."""
    if status is None:
        return False, "status_unknown"
    s = str(status).upper()
    if s not in HALT_STATUSES:
        return False, f"status={s}"
    try:
        h = float(max_hours)
    except (TypeError, ValueError):
        h = DEFAULT_MAX_HOURS
    if not (h == h) or not (_BOUNDS[0] <= h <= _BOUNDS[1]):
        h = DEFAULT_MAX_HOURS
    if first_seen_ms is not None:
        elapsed = now_ms - int(first_seen_ms)
        if elapsed < 0:   # 시계 역행·깨진 값 = 상한을 셀 수 없다 → 유예 안 함
            return False, "clock_backwards"
        if elapsed >= h * 3_600_000:
            return False, f"timeout>={h:g}h"
    return True, f"status={s}"


def status_map_from_exchange_info(info: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    for s in (info or {}).get("symbols", []) if isinstance(info, dict) else []:
        sym, st = s.get("symbol"), s.get("status")
        if sym and st:
            out[str(sym)] = str(st)
    return out


def symbol_status(fetch_exchange_info: Callable[[], Any], symbol: str, redis: Any = None) -> Optional[str]:
    """종목 status. 60초 Redis 캐시(장애면 캐시 없이) · 조회 실패 = None."""
    if redis is not None:
        try:
            raw = redis.get(STATUS_CACHE_KEY)
            if raw:
                m = json.loads(raw.decode() if isinstance(raw, bytes) else raw)
                if isinstance(m, dict) and symbol in m:
                    return str(m[symbol])
        except Exception:  # noqa: BLE001 — 캐시 장애는 조회로 넘어간다
            pass
    try:
        m = status_map_from_exchange_info(fetch_exchange_info())
    except Exception as e:  # noqa: BLE001
        logger.warning("[Fix532] exchangeInfo 조회 실패 — 유예 판단 안 함(옛 동작): %s", type(e).__name__)
        return None
    if not m:
        return None
    if redis is not None:
        try:
            redis.setex(STATUS_CACHE_KEY, STATUS_CACHE_TTL, json.dumps(m))
        except Exception:  # noqa: BLE001
            pass
    return m.get(symbol)


def _max_hours(db: Any) -> float:
    try:
        from app.services.system_settings_service import SystemSettingsService
        raw = SystemSettingsService(db).get("reconcile_halt_defer_hours")
        return float(raw) if raw is not None else DEFAULT_MAX_HOURS
    except Exception:  # noqa: BLE001
        return DEFAULT_MAX_HOURS


def check_defer(db: Any, client: Any, redis: Any, strategy: Any, *, now_ms: Optional[int] = None) -> tuple[bool, str, bool]:
    """reconcile 이 STOPPED 로 확정하기 직전에 부른다 → (유예, 이유, 이번에 위험 이벤트를 남길까).

    예외를 밖으로 던지지 않는다 — 판단이 안 되면 (False, …) = 옛 동작.
    """
    if redis is None:   # 유예 시작 시각을 못 남기면 6시간 상한을 지킬 수 없다 → 옛 동작
        return False, "no_redis", False
    try:
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        status = symbol_status(client.get_exchange_info, strategy.symbol, redis)
        if status is None or str(status).upper() not in HALT_STATUSES:
            if status is not None:   # 정지가 풀렸다 = 지난 유예 시각은 더 쓰지 않는다(다음 정지 때 새로 센다)
                clear_defer(redis, strategy.id)
            return False, f"status={status}", False
        key = DEFER_KEY.format(sid=strategy.id)
        try:
            # 시작 시각은 처음 한 번만 남긴다(nx) — 덮어쓰면 상한이 매 사이클 다시 시작돼 무한 유예가 된다.
            redis.set(key, str(now), nx=True, ex=DEFER_KEY_TTL)
            raw = redis.get(key)
            first = int(raw.decode() if isinstance(raw, bytes) else raw)
        except Exception:  # noqa: BLE001
            return False, "redis_failed", False   # 시작 시각을 못 읽으면 6시간 상한을 지킬 수 없다 → 옛 동작
        defer, why = should_defer_stop(status, first, now, _max_hours(db))
        emit = False
        if defer:
            try:
                emit = bool(redis.set(EVENT_KEY.format(sid=strategy.id), "1", nx=True, ex=EVENT_KEY_TTL))
            except Exception:  # noqa: BLE001
                emit = False   # 알림만 못 남김 — 유예 자체는 유지
        return defer, why, emit
    except Exception as e:  # noqa: BLE001
        logger.warning("[Fix532] #%s 유예 판단 실패 — 옛 동작: %s", getattr(strategy, "id", "?"), type(e).__name__)
        return False, "error", False


def clear_defer(redis: Any, strategy_id: int) -> None:
    """거래소 포지션과 다시 맞으면 유예 시작 시각을 지운다(다음 정지 때 6시간을 새로 센다)."""
    if redis is None:
        return
    try:
        redis.delete(DEFER_KEY.format(sid=strategy_id))
    except Exception:  # noqa: BLE001
        pass
