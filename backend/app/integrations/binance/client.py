"""Binance USDⓈ-M Futures REST client.

Handles request signing (HMAC-SHA256), endpoint selection (mainnet/testnet),
and a consistent error surface (``BinanceAPIError``). Also emits Prometheus
metrics on every request.
"""
from __future__ import annotations

import contextvars
import hashlib
import hmac
import logging
import time
from typing import Any
from urllib.parse import urlencode

import requests

from app.core.config import settings
from app.observability.metrics import (
    binance_api_request_latency_seconds,
    binance_api_requests_total,
)

logger = logging.getLogger(__name__)


class BinanceAPIError(Exception):
    """Raised when the Binance API returns an error response or HTTP failure."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: int | None = None,
        payload: Any | None = None,
        locally_suppressed: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.payload = payload
        # 🚨 Fix 119: 이 예외가 「거래소 응답」이 아니라 「우리 회로 차단기가 만든 것」인지.
        #   Fix 116 의 합성 예외 문구에 status=418/code=-1003 이 들어 있어서
        #   parse_rate_limit_error 가 이를 '새 rate limit' 으로 오인 →
        #   워커가 maybe_record_ban_from_exc 로 계정 ban 을 now+60s 로 계속 갱신 →
        #   실제 IP ban 이 풀린 뒤에도 최대 60초 더 막히는 되먹임이 생긴다.
        #   parse_* 가 이 플래그를 보고 무시하게 한다.
        self.locally_suppressed = locally_suppressed


# ═══════════════════════════════════════════════════════════════════════════
# 🚨 Fix 116 (2026-08-26): IP ban 전역 회로 차단기
#
# 418 은 「계정」이 아니라 「IP」 ban 이다 → 프로세스/컨테이너 전체가 멈춰야 한다.
# 1차 = 프로세스 메모리 (Redis 장애에도 동작, 가장 빠름)
# 2차 = Redis (컨테이너 여러 개 = scheduler / api / user-stream 공유)
# ═══════════════════════════════════════════════════════════════════════════
_IP_BAN_REDIS_KEY = "api_backoff:ip:ban_until_ms"

# 🎯 Fix 117: 전 심볼 24h 티커 공유 캐시 (weight 40 짜리 호출을 워커들이 공유)
#   TTL 30s: 가장 무거운 소비자가 30초 주기 워커 3개라 TTL<30 이면 대부분 miss.
#   24h 롤링 변동률이 30초에 의미 있게 바뀌지 않으므로 정확도 손실 없음.
#   (티커를 가격 fallback 으로 쓰는 경로는 mark_price 결손 시의 최후 수단이라 허용)
_TICKER_ALL_KEY = "binance:ticker24h:all"
_TICKER_ALL_TTL_SEC = 30

# 🎯 Fix 122: klines 공유 캐시 TTL (봉 길이에 비례 = 짧은 봉일수록 짧게).
#   진행 중인 마지막 봉이 갱신되는 주기를 고려한 보수적 값.
_KLINE_TTL = {
    "1m": 5, "3m": 10, "5m": 10,
    "15m": 20, "30m": 30,
    "1h": 60, "2h": 90, "4h": 180,
    "6h": 240, "8h": 300, "12h": 300,
    "1d": 300, "3d": 600, "1w": 600, "1M": 600,
}

# 🎯 Fix 118 (2026-08-26): REST 호출량 실측 계측
#   배경: Prometheus 는 uvicorn 을 띄우는 api 컨테이너만 긁는다. 정작 호출을
#   쏟아내는 scheduler 컨테이너는 /metrics 를 노출하지 않아 「어느 엔드포인트가
#   얼마나 쓰는지」를 볼 방법이 아예 없었다 → IP ban 원인을 추측으로만 좁혀야 했음.
#   분 단위 버킷 해시에 endpoint 별 카운트 (요청당 HINCRBY 1회, 15분 보관).
#   Redis 장애/지연 시에는 조용히 skip = 거래 경로에 영향 없음.
_REQ_COUNT_KEY = "binance:reqcount:{minute}"
_REQ_COUNT_TTL_SEC = 900

# ═══════════════════════════════════════════════════════════════════════════
# 🚨 Fix 124 (2026-08-26): weight 거버너 — IP ban 을 「사전에」 막는다
#
# 실측(Fix 118, ban 해제 후 정상 가동): 2,935 weight/분 = 한도(2400)의 122%.
#   → 캐시만으로는 부족하다. 넘으면 또 ban → 수십 분 전면 정지 → 사장님 자본 위험.
#
# 설계 원칙: 「스캔은 버려도 되지만 주문은 절대 막으면 안 된다」
#   - 필수(주문/포지션/계정/마진/레버리지) = 어떤 경우에도 통과
#   - 스캔(klines/ticker/premiumIndex) = 임계 초과 시 차단
#   임계를 한도보다 낮게 잡아, 필수 호출이 쓸 여유를 항상 남긴다.
# ═══════════════════════════════════════════════════════════════════════════
BINANCE_WEIGHT_LIMIT_PER_MIN = 2400
SCAN_WEIGHT_BUDGET_PER_MIN = 1500      # 스캔용 상한 (한도의 62.5%)
_WEIGHT_KEY = "binance:weight:{minute}"
# 🔍 Fix 393 (2026-09-23): 「klines 가 분당 885」 까지는 봤는데 **누가** 쓰는지 몰랐다.
#   스케줄러의 guarded_job 이 잡 이름을 여기에 넣어 주면, 가중치를 잡별로 분해할 수 있다.
#   설정하지 않으면 "other" — 판정에는 아무 영향이 없다 (진단 전용).
_caller_var: contextvars.ContextVar[str] = contextvars.ContextVar("binance_caller", default="")
from app.integrations.binance.weight_priority import scan_throttled as _scan_throttled  # noqa: E402 — Fix 416


def set_caller(name: str):
    """호출자(잡 이름)를 이 문맥에 표시한다. 반환값을 `reset_caller` 에 넘겨 되돌린다."""
    return _caller_var.set(name or "")


def reset_caller(token) -> None:
    try:
        _caller_var.reset(token)
    except Exception:
        pass


# 🔍 Fix 391 (2026-09-23): IP 차단 원인 추적용 계측.
#   9/21 20:40 · 9/22 08:40 (429) · 9/22 18:49 (418 ban 334s) 가 났는데,
#   거버너 카운터는 335~717/분(한도 2400의 15~30%)만 보고 있었다 = 세지 않는 경로가 있다.
#   그래서 ① 엔드포인트별 분해 ② **바이낸스가 응답 헤더로 알려주는 실제 사용량**
#   (X-MBX-USED-WEIGHT-1M) ③ 차단을 맞은 요청의 경로 를 남긴다. 판정은 바꾸지 않는다.
_WEIGHT_BY_ENDPOINT_KEY = "binance:weight:by_endpoint:{minute}"   # hash endpoint→weight
_WEIGHT_BY_CALLER_KEY = "binance:weight:by_caller:{minute}"       # hash 잡이름→weight (Fix 393)
_USED_WEIGHT_KEY = "binance:used_weight:{minute}"                 # 바이낸스 헤더 실측 (최대값)
_DIAG_TTL_SEC = 7200          # 2시간 보관 = 다음 차단 때 되짚을 수 있게
_USED_WEIGHT_WARN = 1680      # 한도 2400 의 70% 를 넘으면 경고 (Claude가 정함)
_WEIGHT_TTL_SEC = 180

# 엔드포인트별 weight (Binance USD-M). 미등록은 1로 간주.
_ENDPOINT_WEIGHT = {
    "/fapi/v1/klines": 2,
    "/fapi/v1/ticker/24hr": 40,      # symbol 없는 전체 조회 기준 (최악값)
    "/fapi/v1/premiumIndex": 10,
    "/fapi/v1/openOrders": 40,
    "/fapi/v2/positionRisk": 5,
    "/fapi/v2/account": 5,
    "/fapi/v2/balance": 5,
    "/fapi/v1/income": 30,
}

# 「스캔」 = 없어도 거래가 죽지 않는 조회. 이것만 거버너가 차단한다.
_SCAN_ENDPOINTS = frozenset({
    "/fapi/v1/klines",
    "/fapi/v1/ticker/24hr",
    "/fapi/v1/premiumIndex",
    "/fapi/v1/ticker/price",
    "/fapi/v1/ticker/bookTicker",
})


def estimate_weight(endpoint: str, params: dict | None = None) -> int:
    """🎯 Fix 125: 실제 Binance 규칙에 맞는 weight 산출.

    고정 표만 쓰면 과대평가되어 거버너가 정상 스캔까지 막는다:
      - klines weight 는 limit 에 따라 1/2/5/10 (대부분의 호출은 limit<=100 = 1!)
      - ticker/24hr 는 symbol 지정 시 1, 전체 조회일 때만 40
      - openOrders 도 symbol 지정 시 1, 전체일 때 40
    """
    p = params or {}
    if endpoint == "/fapi/v1/klines":
        try:
            lim = int(p.get("limit") or 500)
        except (TypeError, ValueError):
            lim = 500
        if lim <= 100:
            return 1
        if lim <= 500:
            return 2
        if lim <= 1000:
            return 5
        return 10
    if endpoint in ("/fapi/v1/ticker/24hr", "/fapi/v1/openOrders"):
        return 1 if p.get("symbol") else 40
    if endpoint == "/fapi/v1/premiumIndex":
        return 1 if p.get("symbol") else 10
    return _ENDPOINT_WEIGHT.get(endpoint, 1)


def _add_weight(endpoint: str, params: dict | None = None, sign: int = 1) -> int:
    """이번 분 누적 weight 에 sign 배로 더하고 누적값 반환. 실패 시 0(=차단 안 함).

    sign=-1 은 차단된 요청의 weight 를 되돌릴 때 사용 (Fix 127).
    """
    try:
        from app.core.redis_client import get_redis_client
        r = get_redis_client()
        minute = time.strftime("%Y%m%d%H%M", time.gmtime())
        key = _WEIGHT_KEY.format(minute=minute)
        w = sign * estimate_weight(endpoint, params)
        total = int(r.incrby(key, w))
        # 🔍 Fix 393: 보관을 진단과 같게(2시간). 거버너는 「이번 분」만 읽으므로 판정 영향 없고,
        #   3분 뒤 만료되던 옛 TTL 때문에 진단표의 「우리추정」이 0 으로 보여 오해를 줬다.
        r.expire(key, _DIAG_TTL_SEC)
        try:                       # 🔍 Fix 391: 엔드포인트별 분해 (진단 전용 — 실패해도 판정 무영향)
            bkey = _WEIGHT_BY_ENDPOINT_KEY.format(minute=minute)
            r.hincrby(bkey, endpoint, w)
            r.expire(bkey, _DIAG_TTL_SEC)
            ckey = _WEIGHT_BY_CALLER_KEY.format(minute=minute)
            r.hincrby(ckey, _caller_var.get() or "other", w)
            r.expire(ckey, _DIAG_TTL_SEC)
        except Exception:
            pass
        return total
    except Exception:
        return 0


def note_used_weight(response: Any, *, path: str = "?") -> int:
    """🔍 Fix 391 — 바이낸스가 준 `X-MBX-USED-WEIGHT-1M` 을 그 분의 최대값으로 기록한다.

    우리 카운터(추정)와 달리 이것은 **바이낸스가 센 값**이다. 둘이 벌어지면
    「세지 않는 경로」가 있다는 뜻이고, 차단 직전 분의 값이 곧 원인 규모다.
    반환 = 기록된 값(없으면 0). 진단 전용이라 어떤 실패도 삼킨다.
    """
    try:
        hdrs = getattr(response, "headers", None) or {}
        raw = hdrs.get("X-MBX-USED-WEIGHT-1M") or hdrs.get("x-mbx-used-weight-1m")
        if not raw:
            return 0
        used = int(raw)
    except Exception:
        return 0
    try:
        from app.core.redis_client import get_redis_client
        r = get_redis_client()
        minute = time.strftime("%Y%m%d%H%M", time.gmtime())
        key = _USED_WEIGHT_KEY.format(minute=minute)
        prev = r.get(key)
        prev_i = int(prev.decode() if isinstance(prev, bytes) else prev) if prev else 0
        if used > prev_i:
            r.setex(key, _DIAG_TTL_SEC, str(used))
            if used >= _USED_WEIGHT_WARN:
                logger.warning(
                    "[Fix391] 바이낸스 실측 사용량 %d/2400 (%d%%) — 이 분 최고, 마지막 경로 %s",
                    used, used * 100 // 2400, path,
                )
    except Exception:
        pass
    return used


def record_external_call(path: str, params: dict | None = None, response: Any = None) -> None:
    """🔍 Fix 391 — `BinanceClient` 을 안 타는 생짜 호출(화면용 라우터 등)을 계측에 포함한다.

    막지는 않는다(기존 동작 보존). 다만 거버너·분해·실측이 진실을 보게 한다.
    """
    _add_weight(path, params)
    if response is not None:
        note_used_weight(response, path=path)


def get_weight_breakdown(minutes: int = 30) -> list[dict[str, Any]]:
    """🔍 Fix 391 — 최근 N분의 (분, 우리추정, 바이낸스실측, 엔드포인트별) 진단표."""
    out: list[dict[str, Any]] = []
    try:
        from app.core.redis_client import get_redis_client
        r = get_redis_client()
    except Exception:
        return out
    now = time.time()
    for i in range(minutes):
        minute = time.strftime("%Y%m%d%H%M", time.gmtime(now - i * 60))
        def _i(v):
            try:
                return int(v.decode() if isinstance(v, bytes) else v)
            except Exception:
                return 0
        try:
            est = _i(r.get(_WEIGHT_KEY.format(minute=minute)))
            used = _i(r.get(_USED_WEIGHT_KEY.format(minute=minute)))
            raw = r.hgetall(_WEIGHT_BY_ENDPOINT_KEY.format(minute=minute)) or {}
            by = {(k.decode() if isinstance(k, bytes) else k): _i(v) for k, v in raw.items()}
            rawc = r.hgetall(_WEIGHT_BY_CALLER_KEY.format(minute=minute)) or {}
            byc = {(k.decode() if isinstance(k, bytes) else k): _i(v) for k, v in rawc.items()}
        except Exception:
            continue
        if est or used or by:
            out.append({"minute": minute, "est": est, "used": used,
                        "by_endpoint": by, "by_caller": byc})
    return out


def get_current_weight() -> int:
    """이번 분 누적 weight (진단용)."""
    try:
        from app.core.redis_client import get_redis_client
        raw = get_redis_client().get(
            _WEIGHT_KEY.format(minute=time.strftime("%Y%m%d%H%M", time.gmtime()))
        )
        return int(raw.decode() if isinstance(raw, bytes) else raw) if raw else 0
    except Exception:
        return 0


def _count_request(endpoint: str, status: str) -> None:
    """엔드포인트별 호출 수 집계 (실패해도 무시)."""
    try:
        from app.core.redis_client import get_redis_client
        r = get_redis_client()
        minute = time.strftime("%Y%m%d%H%M", time.gmtime())
        key = _REQ_COUNT_KEY.format(minute=minute)
        r.hincrby(key, f"{endpoint}|{status}", 1)
        r.expire(key, _REQ_COUNT_TTL_SEC)
    except Exception:
        pass


def get_request_counts(minutes: int = 5) -> dict:
    """최근 N분 endpoint 별 호출 수 합계 — 운영 진단용.

    Returns: {"minutes": N, "total": int, "by_endpoint": {ep: count}, "by_status": {...}}
    """
    out_ep: dict[str, int] = {}
    out_st: dict[str, int] = {}
    total = 0
    try:
        from app.core.redis_client import get_redis_client
        r = get_redis_client()
        now = time.time()
        for i in range(max(1, minutes)):
            minute = time.strftime("%Y%m%d%H%M", time.gmtime(now - i * 60))
            h = r.hgetall(_REQ_COUNT_KEY.format(minute=minute)) or {}
            for k, v in h.items():
                k = k.decode() if isinstance(k, bytes) else k
                n = int(v.decode() if isinstance(v, bytes) else v)
                ep, _, st = k.partition("|")
                out_ep[ep] = out_ep.get(ep, 0) + n
                out_st[st] = out_st.get(st, 0) + n
                total += n
    except Exception as e:
        return {"error": str(e), "minutes": minutes, "total": 0, "by_endpoint": {}}
    return {
        "minutes": minutes,
        "total": total,
        "per_minute": round(total / max(1, minutes), 1),
        "by_endpoint": dict(sorted(out_ep.items(), key=lambda x: -x[1])),
        "by_status": out_st,
    }
_ip_ban_until_ms_local: int = 0          # 프로세스 로컬 캐시
_ip_ban_redis_checked_at: float = float("-inf")    # Redis 재확인 쓰로틀 (초) — 시작 직후 첫 확인은 바로(ban-warmup)
_IP_BAN_REDIS_RECHECK_SEC = 5.0

_BAN_UNTIL_RE = __import__("re").compile(r"banned\s+until\s+(\d{13})", __import__("re").IGNORECASE)


def _now_ms() -> int:
    return int(time.time() * 1000)


def _ip_ban_remaining_ms() -> int:
    """남은 IP ban 시간(ms). 0 이면 ban 아님."""
    global _ip_ban_until_ms_local, _ip_ban_redis_checked_at
    now = _now_ms()
    if _ip_ban_until_ms_local > now:
        return _ip_ban_until_ms_local - now

    # 로컬은 풀렸지만 다른 컨테이너가 ban 을 봤을 수 있다 → Redis 확인 (쓰로틀)
    mono = time.monotonic()
    if mono - _ip_ban_redis_checked_at < _IP_BAN_REDIS_RECHECK_SEC:
        return 0
    _ip_ban_redis_checked_at = mono
    try:
        from app.core.redis_client import get_redis_client
        raw = get_redis_client().get(_IP_BAN_REDIS_KEY)
        if raw:
            until = int(raw.decode() if isinstance(raw, bytes) else raw)
            if until > now:
                _ip_ban_until_ms_local = until
                # 🌅 ban-warmup 불변식: 예열 끝 ≥ 차단 끝 + 15분 — 다른 컨테이너가 본 차단도 예열을 끌고 온다(감사 치명)
                if until + POST_BAN_WARMUP_SEC * 1000 > _warmup_until_ms_local:
                    _set_warmup(until + POST_BAN_WARMUP_SEC * 1000)   # 로컬 + Redis(원자) — 공유가 끊기지 않게(속성 시험이 찾음)
                return until - now
    except Exception:
        # Redis 장애 = 로컬 캐시만으로 동작 (fail-open, 기존 흐름 유지).
        # 단 재확인을 60s 뒤로 밀어 매 5초 연결 타임아웃으로 느려지는 것을 방지.
        _ip_ban_redis_checked_at = mono + 60.0
    return 0


# ════════════════════════════════════════════════════════
# 🌅 차단 뒤 예열 (2026-11-22 ban-warmup): 11/21~22 실측 — 차단이 풀리는 순간 밀린 요청이 몰려
#   짧은 새 차단 → 429 → 60초 뒤 재개 → 장기 차단(13,864초 → … → 16,952초)이 28시간 반복, 학습 잡 전면 정지.
#   차단이 끝난 뒤 POST_BAN_WARMUP_SEC 동안 스캔 상한을 낮추고 학습 잡 스캔은 막는다. 필수(주문·포지션·계정)는 그대로 통과.
# ════════════════════════════════════════════════════════
_WARMUP_REDIS_KEY = "api_backoff:ip:warmup_until_ms"
POST_BAN_WARMUP_SEC = 900                 # Claude가 정함 — 차단 끝난 뒤 15분
WARMUP_SCAN_BUDGET_PER_MIN = 500          # Claude가 정함 — 예열 중 스캔 상한(평상 1,500)
WARMUP_LOW_BUDGET_PER_MIN = 0             # 예열 중 학습·관측 잡 스캔 = 전부 거절
DEFAULT_429_BLOCK_SEC = 120               # Claude가 정함 — 시각·Retry-After 없는 429 (옛 60초는 바로 재개해 재차단)
_warmup_until_ms_local: int = 0
_warmup_redis_checked_at: float = float("-inf")   # 시작 직후에도 첫 재확인은 바로(monotonic 이 0 근처여도 — Gemini 심판)


# 더 늦은 값으로만 원자 갱신(GET·SET 사이 경합으로 짧은 값이 긴 값을 덮지 않게 — duel 감사·Gemini 심판)
_SET_MAX_LUA = (
    "local cur = tonumber(redis.call('GET', KEYS[1]) or '0') "
    "if tonumber(ARGV[1]) > cur then redis.call('SET', KEYS[1], ARGV[1], 'PX', ARGV[2]) return 1 end return 0"
)


def _redis_set_max(r, key: str, until_ms: int, now_ms: int) -> None:
    """Redis 키를 until_ms 로 올리되 기존보다 늦을 때만(원자). eval 을 못 쓰면 옛 GET·SETEX 로 대신."""
    ttl_ms = max(1000, until_ms - now_ms + 5000)
    try:
        r.eval(_SET_MAX_LUA, 1, key, str(until_ms), str(ttl_ms))
        return
    except Exception:  # noqa: BLE001 — 모의 객체·구버전 Redis
        pass
    raw = r.get(key)
    cur = int(raw.decode() if isinstance(raw, bytes) else raw) if raw else 0
    if until_ms > cur:
        r.setex(key, max(1, ttl_ms // 1000), str(until_ms))


def _warmup_until_ms_local_set(until_ms: int) -> None:
    """로컬 예열 시각만 올림(Redis 쓰기 없음 — 차단 재확인 경로용)."""
    global _warmup_until_ms_local
    if until_ms > _warmup_until_ms_local:
        _warmup_until_ms_local = until_ms


def _set_warmup(until_ms: int) -> None:
    """예열 종료 시각 기록(로컬 + Redis) — 더 늦은 값으로만."""
    global _warmup_until_ms_local
    now = _now_ms()
    if until_ms <= now:
        return
    if until_ms > _warmup_until_ms_local:
        _warmup_until_ms_local = until_ms
    try:
        from app.core.redis_client import get_redis_client
        _redis_set_max(get_redis_client(), _WARMUP_REDIS_KEY, until_ms, now)
    except Exception:
        pass


def _in_warmup() -> bool:
    """차단은 끝났고 예열 종료 전인가. Redis 는 5초마다 재확인(다른 컨테이너가 본 차단 공유). 실패 = 로컬만."""
    global _warmup_until_ms_local, _warmup_redis_checked_at
    if _ip_ban_remaining_ms() > 0:
        return False
    now = _now_ms()
    mono = time.monotonic()
    if _warmup_until_ms_local <= now and mono - _warmup_redis_checked_at >= _IP_BAN_REDIS_RECHECK_SEC:
        _warmup_redis_checked_at = mono
        try:
            from app.core.redis_client import get_redis_client
            raw = get_redis_client().get(_WARMUP_REDIS_KEY)
            if raw:
                until = int(raw.decode() if isinstance(raw, bytes) else raw)
                if until > _warmup_until_ms_local:
                    _warmup_until_ms_local = until
        except Exception:
            _warmup_redis_checked_at = mono + 60.0
    return now < _warmup_until_ms_local


def _set_ip_ban(until_ms: int, *, source: str = "") -> None:
    """IP ban 마킹 (로컬 + Redis). 더 늦은 만료로만 갱신. 예열 종료 시각(차단 끝 + 15분)도 함께 기록."""
    global _ip_ban_until_ms_local
    now = _now_ms()
    if until_ms <= now:
        return
    _set_warmup(until_ms + POST_BAN_WARMUP_SEC * 1000)
    if until_ms > _ip_ban_until_ms_local:
        _ip_ban_until_ms_local = until_ms
        logger.error(
            "[Fix116] 🚨 IP ban 감지 — 모든 REST 호출 로컬 차단! 만료까지 %ds (%s)",
            (until_ms - now) // 1000, source,
        )
    try:
        from app.core.redis_client import get_redis_client
        _redis_set_max(get_redis_client(), _IP_BAN_REDIS_KEY, until_ms, now)
    except Exception:
        pass


def _mark_ip_ban_from_response(response: "requests.Response") -> None:
    """418/429 응답에서 「banned until <ms>」 추출 → 전역 마킹.

    명시 시각이 없으면 보수적으로 60초.
    Fix 494: 응답 URL 이 testnet 이면 testnet 전용 키에만 기록(mainnet 을 막지 않는다).
    """
    _setter = _set_testnet_ban if _is_testnet_response(response) else _set_ip_ban
    try:
        text = response.text or ""
    except Exception:
        text = ""
    m = _BAN_UNTIL_RE.search(text)
    if m:
        _setter(int(m.group(1)), source=f"status={response.status_code} explicit")
        return
    if response.status_code != 429:   # 418 등은 옛 기본 60초 그대로(바꾸는 건 429 만 — 감사)
        _setter(_now_ms() + 60_000, source=f"status={response.status_code} default60s")
        return
    sec = DEFAULT_429_BLOCK_SEC   # 429: 시각 없으면 Retry-After(1~3600초) → 없으면 120초 (옛 60초는 바로 재개해 재차단, ban-warmup)
    try:
        ra = (getattr(response, "headers", None) or {}).get("Retry-After")
        if ra is not None and str(ra).strip().isdigit() and 1 <= int(str(ra).strip()) <= 3600:
            sec = int(str(ra).strip())
    except Exception:  # noqa: BLE001
        pass
    _setter(_now_ms() + sec * 1000, source=f"status={response.status_code} default{sec}s")


def get_ip_ban_remaining_sec() -> int:
    """운영/진단용 — 남은 IP ban 초."""
    return _ip_ban_remaining_ms() // 1000


def clear_ip_ban() -> None:
    """운영자 강제 해제 (실 ban 중 사용 금지 — ban 이 연장된다!)."""
    global _ip_ban_until_ms_local
    _ip_ban_until_ms_local = 0
    try:
        from app.core.redis_client import get_redis_client
        get_redis_client().delete(_IP_BAN_REDIS_KEY)
    except Exception:
        pass


# ════════════════════════════════════════════════════════
# 🧪 Fix 494 (2026-11-22): testnet 차단은 testnet 만 막는다.
#   실측 11/22 15:03:02 UTC — 계정 4(testnet, 키 무효 401) 고아 주문 점검이 맞은 testnet 418(17,637초)이
#   하나뿐인 전역 키에 기록돼 mainnet 요청 전부(감시·익절·대조)가 4.9시간 로컬 차단됐다.
#   같은 순간 mainnet /fapi/v1/time = 200, x-mbx-used-weight-1m = 1 (mainnet 은 차단 아님).
#   api 쪽 차단 감지도 전부 testnet openOrders(5초마다 401) 바로 뒤였다.
#   → 응답 URL 이 testnet 이면 testnet 전용 키에만 기록. mainnet 키·예열은 mainnet 응답만 쓴다.
# ════════════════════════════════════════════════════════
_TESTNET_BAN_REDIS_KEY = "api_backoff:ip:testnet:ban_until_ms"
_testnet_ban_until_ms_local: int = 0
_testnet_ban_redis_checked_at: float = float("-inf")


def _is_testnet_response(response) -> bool:
    """응답(또는 그 요청)의 URL 에 testnet 이 있나. 모르면 False(= mainnet, 옛 동작)."""
    try:
        url = getattr(response, "url", None)
        if not isinstance(url, str):
            url = getattr(getattr(response, "request", None), "url", None)
        return isinstance(url, str) and "testnet" in url.lower()
    except Exception:  # noqa: BLE001
        return False


def _testnet_ban_remaining_ms() -> int:
    """남은 testnet 차단(ms). 0 = 차단 아님. Redis 는 5초마다 재확인, 실패 = 로컬만."""
    global _testnet_ban_until_ms_local, _testnet_ban_redis_checked_at
    now = _now_ms()
    if _testnet_ban_until_ms_local > now:
        return _testnet_ban_until_ms_local - now
    mono = time.monotonic()
    if mono - _testnet_ban_redis_checked_at < _IP_BAN_REDIS_RECHECK_SEC:
        return 0
    _testnet_ban_redis_checked_at = mono
    try:
        from app.core.redis_client import get_redis_client
        raw = get_redis_client().get(_TESTNET_BAN_REDIS_KEY)
        if raw:
            until = int(raw.decode() if isinstance(raw, bytes) else raw)
            if until > now:
                _testnet_ban_until_ms_local = until
                return until - now
    except Exception:  # noqa: BLE001
        _testnet_ban_redis_checked_at = mono + 60.0
    return 0


def _set_testnet_ban(until_ms: int, *, source: str = "") -> None:
    """testnet 차단 기록(로컬 + Redis) — 더 늦은 값으로만. mainnet 키·예열은 건드리지 않는다."""
    global _testnet_ban_until_ms_local
    now = _now_ms()
    if until_ms <= now:
        return
    if until_ms > _testnet_ban_until_ms_local:
        _testnet_ban_until_ms_local = until_ms
        logger.warning(
            "[Fix494] 🧪 testnet 차단 감지 — testnet 요청만 로컬 차단 (mainnet 은 그대로) 만료까지 %ds (%s)",
            (until_ms - now) // 1000, source,
        )
    try:
        from app.core.redis_client import get_redis_client
        _redis_set_max(get_redis_client(), _TESTNET_BAN_REDIS_KEY, until_ms, now)
    except Exception:  # noqa: BLE001
        pass


def get_testnet_ban_remaining_sec() -> int:
    """운영/진단용 — 남은 testnet 차단 초."""
    return _testnet_ban_remaining_ms() // 1000


class BinanceClient:
    """Thin but complete REST client for the USDⓈ-M Futures API."""

    # recvWindow: 요청 타임스탬프가 서버 시간과 최대 이만큼 어긋나도 허용.
    # Docker Desktop on Windows 환경에서 VM 시계가 드리프트하는 경우 대비 30초로 넉넉히.
    # 보안상 너무 크게 두면 replay 공격 창이 커지므로 운영에선 5000 권장.
    RECV_WINDOW_MS = 30000
    DEFAULT_TIMEOUT_SECONDS = 10

    def __init__(
        self,
        *,
        api_key: str,
        api_secret: str,
        is_testnet: bool = False,
        base_url: str | None = None,
        session: requests.Session | None = None,
        timeout_seconds: float | None = None,
    ) -> None:
        self.api_key = api_key
        self.api_secret = api_secret
        self.is_testnet = is_testnet
        if base_url:
            self.base_url = base_url.rstrip("/")
        else:
            self.base_url = (
                settings.binance_futures_testnet_base_url if is_testnet else settings.binance_futures_base_url
            ).rstrip("/")
        self.session = session or requests.Session()
        self.timeout_seconds = timeout_seconds or self.DEFAULT_TIMEOUT_SECONDS

    # ------------------------------------------------------------------
    # Public REST endpoints
    # ------------------------------------------------------------------
    def get_exchange_info(self) -> dict[str, Any]:
        return self._request("GET", "/fapi/v1/exchangeInfo", signed=False)

    def get_server_time(self) -> dict[str, Any]:
        return self._request("GET", "/fapi/v1/time", signed=False)

    def ping(self) -> dict[str, Any]:
        return self._request("GET", "/fapi/v1/ping", signed=False)

    def get_klines(
        self, *, symbol: str, interval: str = "1d", limit: int = 30,
        start_time: int | None = None, end_time: int | None = None,
    ) -> list[list[Any]]:
        """Binance Futures /fapi/v1/klines — historical candle 데이터.

        반환 포맷 (Binance 표준):
          [[open_time, open, high, low, close, volume, close_time, ...], ...]
          close_time 후 ignore. interval 지원: 1m/5m/15m/1h/4h/1d/1w/1M 등.

        2026-05-06 (사용자 요청 — 변동률 순위 기능):
          period 별 가격 변화율 = (close[-1] - close[0]) / close[0] × 100
          calling: get_klines(symbol="BTCUSDT", interval="1d", limit=8) → 7일 변동률 계산.
        """
        params: dict[str, Any] = {
            "symbol": symbol.upper(), "interval": interval, "limit": int(limit),
        }
        # 🕐 Fix 242 (2026-08-31): **과거 시점** 조회 지원.
        #   진입 당시 지표를 복원하려면 「그때까지의 캔들」이 필요한데, 옛 시그니처는
        #   최신 봉만 줄 수 있었다. entry_context 가 12.1% 밖에 안 채워져 있어
        #   과거 진입의 차트·지표를 사후 재구성할 방법이 없었다.
        #   ⚠️ 시점을 지정하면 **캐시를 쓰지 않는다** — 캐시 키가 limit 만 담고 있어
        #      시점이 다른 요청끼리 서로의 결과를 먹으면 조용히 틀린 지표가 나온다
        #      (Fix 123 이 정확히 그 종류의 사고였다).
        _time_scoped = start_time is not None or end_time is not None
        if start_time is not None:
            params["startTime"] = int(start_time)
        if end_time is not None:
            params["endTime"] = int(end_time)
        if _time_scoped:
            return self._request(
                "GET", "/fapi/v1/klines", signed=False, params=params
            )

        # ══════════════════════════════════════════════════════════════════
        # 🚨 Fix 122 (2026-08-26): klines 공유 캐시 — IP ban 최대 원인 제거
        #
        # 실측 (Fix 118 계측, ban 해제 직후 5분):
        #   /fapi/v1/klines 1,953회 = 분당 391회 = 전체 호출의 95%
        #   총 1,094 weight/분 = 한도(2400)의 45.6%
        #
        # 왜 이렇게 많은가: peak_break_reversal / resistance_reversal 이 각각
        #   30초마다 「같은」 활성 심볼 33개를 조회하고, 워커 내부에서도
        #   심볼당 2~3회 부른다. 서로의 결과를 재사용하지 않는다.
        #
        # 캐시 키에 limit 을 포함하는 것이 중요:
        #   limit 없이 캐싱하면 20봉 캐시가 80봉 요청을 만족시켜
        #   정점 판정(peak_confirmation, 40봉 필요)이 조용히 오작동한다.
        #   (ChartAnalyzer 의 기존 캐시가 정확히 그 버그를 갖고 있었다 → Fix 123)
        #
        # TTL 은 봉 길이에 비례. 짧은 봉일수록 짧게 = 정확도 우선.
        # ══════════════════════════════════════════════════════════════════
        ttl = _KLINE_TTL.get(interval, 15)
        ckey = f"binance:kl:{symbol.upper()}:{interval}:{int(limit)}"
        import json as _json
        _r = None
        try:
            from app.core.redis_client import get_redis_client
            _r = get_redis_client()
            hit = _r.get(ckey)
            if hit:
                return _json.loads(hit.decode() if isinstance(hit, bytes) else hit)
        except Exception:
            _r = None      # Redis 장애 = 직접 조회 (기존 동작 유지)

        data = self._request("GET", "/fapi/v1/klines", signed=False, params=params)
        if _r is not None and isinstance(data, list) and data:
            try:
                _r.setex(ckey, ttl, _json.dumps(data))
            except Exception:
                pass
        return data

    def get_24hr_ticker(self, symbol: str | None = None) -> list[dict[str, Any]] | dict[str, Any]:
        """Binance Futures /fapi/v1/ticker/24hr — 24h 변동률 (priceChangePercent 등).

        symbol=None 이면 모든 심볼 반환 (list).
        """
        params: dict[str, Any] = {}
        if symbol:
            params["symbol"] = symbol.upper()
            return self._request("GET", "/fapi/v1/ticker/24hr", signed=False, params=params)

        # ══════════════════════════════════════════════════════════════════
        # 🚨 Fix 117 (2026-08-26): 전 심볼 티커 = weight 40 → 공유 캐시!
        #
        # 사장님 IP ban(418) 재발 방지. 실측: 이 「symbol 없는」 전체 조회를
        #   12개 워커가 각자 호출하고, 그중 3개(unified_15m / auto_long_bottom /
        #   realtime_reentry)는 30초마다 → 40 weight × 120회/h × 3 = 14,400 weight/h
        #   (Binance USD-M 한도는 분당 2,400 weight)
        #
        # 24h 롤링 통계는 20초 사이에 의미 있게 변하지 않는다 →
        # 한 곳(여기)에서 캐시하면 워커 코드 변경 0으로 전체가 혜택 (헌법 6).
        # symbol 지정 호출(weight 1~2)은 캐시하지 않는다 = 정확도 유지.
        # ══════════════════════════════════════════════════════════════════
        import json as _json
        _r = None
        try:
            from app.core.redis_client import get_redis_client
            _r = get_redis_client()
            _cached = _r.get(_TICKER_ALL_KEY)
            if _cached:
                return _json.loads(_cached.decode() if isinstance(_cached, bytes) else _cached)
        except Exception:
            _r = None      # Redis 장애 = 캐시 없이 직접 조회 (기존 동작 유지)

        data = self._request("GET", "/fapi/v1/ticker/24hr", signed=False, params=params)
        if _r is not None and isinstance(data, list) and data:
            try:
                _r.setex(_TICKER_ALL_KEY, _TICKER_ALL_TTL_SEC, _json.dumps(data))
            except Exception:
                pass
        return data

    # ------------------------------------------------------------------
    # Account / position
    # ------------------------------------------------------------------
    def get_account(self) -> dict[str, Any]:
        return self._request("GET", "/fapi/v2/account", signed=True)

    def get_balance(self) -> list[dict[str, Any]]:
        return self._request("GET", "/fapi/v2/balance", signed=True)

    def get_position_risk(self, symbol: str | None = None) -> list[dict[str, Any]] | dict[str, Any]:
        params: dict[str, Any] = {}
        if symbol:
            params["symbol"] = symbol
        return self._request("GET", "/fapi/v2/positionRisk", params=params, signed=True)

    def change_leverage(self, *, symbol: str, leverage: int) -> dict[str, Any]:
        return self._request(
            "POST",
            "/fapi/v1/leverage",
            params={"symbol": symbol, "leverage": leverage},
            signed=True,
        )

    def change_margin_type(self, *, symbol: str, margin_type: str) -> dict[str, Any]:
        return self._request(
            "POST",
            "/fapi/v1/marginType",
            params={"symbol": symbol, "marginType": margin_type},
            signed=True,
        )

    def change_position_mode(self, *, dual_side_position: bool) -> dict[str, Any]:
        return self._request(
            "POST",
            "/fapi/v1/positionSide/dual",
            params={"dualSidePosition": "true" if dual_side_position else "false"},
            signed=True,
        )

    def add_position_margin(
        self,
        *,
        symbol: str,
        position_side: str,
        amount: str,
        margin_type: int = 1,
    ) -> dict[str, Any]:
        """ISOLATED 마진 모드 포지션에 증거금 추가/감소.

        Binance Futures: **POST /fapi/v1/positionMargin** (사용자 #102 사례 fix 2026-05-06):
          이전 path `/fapi/v1/positionMargin/modify` 는 잘못 — Binance 가 -5000
          ("Path is invalid") 응답. 공식 endpoint 는 `/positionMargin` (no /modify).

        - margin_type=1 → 증거금 추가 (add)
        - margin_type=2 → 증거금 감소 (reduce)
        - position_side: hedge mode 시 LONG/SHORT, one-way 시 BOTH
        - **CROSS 모드 포지션은 -4046 에러 ("No need to change margin type")** 비슷한 거절.
          호출자가 사전에 isolated 인지 확인하거나 거래소 응답 에러로 처리.
        """
        return self._request(
            "POST",
            "/fapi/v1/positionMargin",
            params={
                "symbol": symbol,
                "positionSide": position_side,
                "amount": amount,
                "type": margin_type,
            },
            signed=True,
        )

    # ------------------------------------------------------------------
    # Orders
    # ------------------------------------------------------------------
    def place_order(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/fapi/v1/order", params=payload, signed=True)

    def test_order(self, payload: dict[str, Any]) -> dict[str, Any]:
        """모의 주문 (Fix 542) — 거래소 문서: 「this order will not be submitted to matching engine」. 키·권한·수량 규칙만 검사된다."""
        return self._request("POST", "/fapi/v1/order/test", params=payload, signed=True)

    def get_order(
        self,
        *,
        symbol: str,
        order_id: int | None = None,
        orig_client_order_id: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"symbol": symbol}
        if order_id is not None:
            params["orderId"] = order_id
        if orig_client_order_id is not None:
            params["origClientOrderId"] = orig_client_order_id
        return self._request("GET", "/fapi/v1/order", params=params, signed=True)

    def cancel_order(
        self,
        *,
        symbol: str,
        order_id: int | None = None,
        orig_client_order_id: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"symbol": symbol}
        if order_id is not None:
            params["orderId"] = order_id
        if orig_client_order_id is not None:
            params["origClientOrderId"] = orig_client_order_id
        return self._request("DELETE", "/fapi/v1/order", params=params, signed=True)

    def cancel_all_orders(self, *, symbol: str) -> dict[str, Any]:
        return self._request("DELETE", "/fapi/v1/allOpenOrders", params={"symbol": symbol}, signed=True)

    def list_open_orders(self, *, symbol: str | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {}
        if symbol:
            params["symbol"] = symbol
        return self._request("GET", "/fapi/v1/openOrders", params=params, signed=True)

    def list_all_orders(self, *, symbol: str, start_time: int, limit: int = 1000) -> list[dict[str, Any]]:
        """주문 기록(체결·취소 포함, weight 5). 거래소 규칙: 조회 기간 7일 이내."""
        return self._request("GET", "/fapi/v1/allOrders",
                             params={"symbol": symbol, "startTime": int(start_time), "limit": limit}, signed=True)

    def get_ticker_prices(self) -> list[dict[str, Any]]:
        """전 종목 현재가(weight 2)."""
        return self._request("GET", "/fapi/v1/ticker/price", params={}, signed=False)

    def get_funding_rates(self, *, symbol: str | None = None, start_time: int | None = None, end_time: int | None = None, limit: int = 1000) -> list[dict[str, Any]]:
        """펀딩비 기록(공개 · 오래된 것부터 · Fix 603). symbol 없으면 모든 종목. 거래소 한도 = IP 당 5분 500회(weight 와 별도)."""
        params: dict[str, Any] = {"limit": int(limit)}
        if symbol:
            params["symbol"] = symbol
        if start_time is not None:
            params["startTime"] = int(start_time)
        if end_time is not None:
            params["endTime"] = int(end_time)
        return self._request("GET", "/fapi/v1/fundingRate", params=params, signed=False)

    def get_income(self, *, start_time: int, end_time: int, limit: int = 1000) -> list[dict[str, Any]]:
        """계정 입출·손익 기록(실현손익·수수료·펀딩비·이체 · weight 30 · Fix 603). 거래소 보관 3개월."""
        return self._request("GET", "/fapi/v1/income", params={"startTime": int(start_time), "endTime": int(end_time), "limit": int(limit)}, signed=True)

    # ------------------------------------------------------------------
    # User data stream
    # ------------------------------------------------------------------
    def start_user_stream(self) -> dict[str, Any]:
        return self._request("POST", "/fapi/v1/listenKey", signed=False, api_key_required=True)

    def keepalive_user_stream(self) -> dict[str, Any]:
        return self._request("PUT", "/fapi/v1/listenKey", signed=False, api_key_required=True)

    def close_user_stream(self) -> dict[str, Any]:
        return self._request("DELETE", "/fapi/v1/listenKey", signed=False, api_key_required=True)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------
    def _sign(self, query_string: str) -> str:
        return hmac.new(
            self.api_secret.encode("utf-8"),
            query_string.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        signed: bool = False,
        api_key_required: bool = False,
    ) -> Any:
        params = dict(params or {})
        url = f"{self.base_url}{path}"
        headers: dict[str, str] = {}

        if signed or api_key_required:
            headers["X-MBX-APIKEY"] = self.api_key

        if signed:
            params["timestamp"] = int(time.time() * 1000)
            params["recvWindow"] = self.RECV_WINDOW_MS
            query_string = urlencode(
                [(k, v) for k, v in params.items() if v is not None],
                doseq=True,
            )
            signature = self._sign(query_string)
            params["signature"] = signature

        # ══════════════════════════════════════════════════════════════════
        # 🚨 Fix 116 (2026-08-26): IP ban 전역 회로 차단기 (헌법 6 단일 진실)
        #
        # 사장님 실측 사고: IP(159.65.137.250) 가 418 ban 상태인데도
        #   peak_break_reversal 이 2초에 18번 호출 → 매 요청이 ban 을 연장!
        #   06:08:43 → 06:28:43 → 06:30:44 → 06:34:47 (계속 밀림)
        #   Binance 는 ban 기간의 요청도 카운트해서 ban 을 연장/승격한다.
        #
        # 왜 워커별 가드로는 못 막나:
        #   워커들은 루프 「시작 전」에 한 번만 is_account_banned() 를 본다.
        #   루프 도중 ban 이 걸리면 33개 심볼을 끝까지 다 두드린다.
        #   (_get_15m_high 처럼 418 예외를 삼키고 None 반환 = 다음 심볼로 진행!)
        #   → 워커 20개를 개별 수정하는 대신 「네트워크 나가기 직전」 한 곳에서 차단.
        #
        # 418 은 계정이 아니라 「IP」 ban 이므로 전역 키를 쓴다.
        # ══════════════════════════════════════════════════════════════════
        _is_tn = bool(getattr(self, "is_testnet", False)) or "testnet" in str(getattr(self, "base_url", "")).lower()
        _ban_left = _testnet_ban_remaining_ms() if _is_tn else _ip_ban_remaining_ms()   # Fix 494: 망별 차단
        if _ban_left > 0:
            binance_api_requests_total.labels(
                endpoint=path, method=method, status="ip_banned_skip",
            ).inc()
            _count_request(path, "ip_banned_skip")   # Fix 118
            raise BinanceAPIError(
                f"Binance API error: status=418, code=-1003, "
                f"msg=IP ban active{' (testnet)' if _is_tn else ''} — request suppressed locally "
                f"({_ban_left // 1000}s left). Fix116 circuit breaker.",
                status_code=418,
                code=-1003,
                locally_suppressed=True,      # Fix 119: ban 재기록 되먹임 차단
            )

        # 🚨 Fix 124: weight 거버너 — 스캔 호출만 차단, 주문/포지션은 항상 통과
        # ⚖️ Fix 416: 학습·관측 잡은 더 낮은 선(1,100)에서 먼저 물러선다 — 15분봉 직후 겹칠 때 실매매 스캐너 몫 400 을 남긴다
        _wtotal = _add_weight(path, params)
        try:
            _wcaller = _caller_var.get()
        except Exception:  # noqa: BLE001
            _wcaller = ""
        _warm = (not _is_tn) and _in_warmup()   # Fix 494: 예열은 mainnet 만 · 🌅 ban-warmup: 차단 끝난 뒤 15분은 스캔 500 · 학습 잡 0 (필수 요청은 scan_throttled 가 항상 통과)
        _wbudget = WARMUP_SCAN_BUDGET_PER_MIN if _warm else SCAN_WEIGHT_BUDGET_PER_MIN
        _wlimit = _scan_throttled(path, _wtotal, _wcaller, scan_endpoints=_SCAN_ENDPOINTS, budget=_wbudget,
                                  **({"low_budget": WARMUP_LOW_BUDGET_PER_MIN} if _warm else {}))
        if _wlimit is not None:
            _wlow = _wlimit != _wbudget
            # 🚨 Fix 127 (2026-08-26): 차단한 요청의 weight 는 되돌린다!
            #   옛: _add_weight 를 판정보다 먼저 불러 「차단된 요청」까지 누적 →
            #       카운터가 부풀고 → 더 많이 차단하고 → 더 부푸는 악순환.
            #   사장님 실측: 실제 전송 426회/분(≈450 weight, 한도의 19%)인데
            #       표본이 2135 까지 치솟고 스캔의 18%(274건)가 잘못 차단됨.
            #       = 안전장치가 오히려 매매 판정용 지표를 결손시키고 있었다.
            #   신: 거래소로 「실제 나간」 요청만 센다.
            _add_weight(path, params, sign=-1)
            _wstatus = "weight_throttled_low" if _wlow else "weight_throttled"
            binance_api_requests_total.labels(
                endpoint=path, method=method, status=_wstatus,
            ).inc()
            _count_request(path, _wstatus)
            raise BinanceAPIError(
                f"Binance API error: status=429, code=-1003, "
                f"msg=weight budget exceeded — scan suppressed locally "
                f"({_wtotal}/{_wlimit} this minute{' · low-priority ' + _wcaller if _wlow else ''}). Fix124 governor.",
                status_code=429,
                code=-1003,
                locally_suppressed=True,     # Fix 119: ban 재기록 되먹임 차단
            )

        start = time.perf_counter()
        status_label = "error"
        try:
            response = self.session.request(
                method=method,
                url=url,
                params=params if method in {"GET", "DELETE"} else None,
                data=params if method in {"POST", "PUT"} else None,
                headers=headers,
                timeout=self.timeout_seconds,
            )
            status_label = str(response.status_code)
            note_used_weight(response, path=path)      # 🔍 Fix 391 실측 기록
            if response.status_code >= 400:
                # Fix 116: 418/429 = IP ban → 전역 마킹 (다음 요청부터 네트워크 X)
                if response.status_code in (418, 429):
                    logger.error(
                        "[Fix391] 🚨 %d 를 맞은 요청 = %s %s params=%s (이 경로가 한도를 넘겼다)",
                        response.status_code, method, path,
                        {k: v for k, v in (params or {}).items() if k not in ("signature", "timestamp")},
                    )
                    _mark_ip_ban_from_response(response)
                self._raise_for_error(response)
            if not response.content:
                return {}
            return response.json()
        except requests.RequestException as e:
            logger.warning("Binance request error: method=%s path=%s error=%s", method, path, e)
            raise BinanceAPIError(f"network error: {e}") from e
        finally:
            elapsed = time.perf_counter() - start
            binance_api_requests_total.labels(endpoint=path, method=method, status=status_label).inc()
            binance_api_request_latency_seconds.labels(endpoint=path, method=method).observe(elapsed)
            # Fix 118: scheduler 컨테이너는 /metrics 가 없으므로 Redis 로도 집계
            _count_request(path, status_label)

    @staticmethod
    def _raise_for_error(response: requests.Response) -> None:
        try:
            payload = response.json()
        except ValueError:
            payload = {"raw": response.text}
        message = payload.get("msg") if isinstance(payload, dict) else None
        code = payload.get("code") if isinstance(payload, dict) else None
        raise BinanceAPIError(
            f"Binance API error: status={response.status_code}, code={code}, msg={message}",
            status_code=response.status_code,
            code=code,
            payload=payload,
        )
