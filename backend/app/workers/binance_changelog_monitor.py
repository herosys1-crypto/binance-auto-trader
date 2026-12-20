"""Binance 공식 API CHANGELOG / 공지 자동 모니터링 worker.

배경 (2026-06-01 사장님 mainnet 첫날 사고 후속):
Binance 가 2026-04-23 에 WebSocket private endpoint 를 /ws/ → /private/ws/ 로
마이그레이션. 우리가 testnet 운영 중 이 공지를 인지 못 함 → mainnet 진입 시
모든 user-stream 문제 한꺼번에 가시화 (PENDING 머무름, realized_pnl=0, 통계 부정확
등 chain). 같은 사고 재발 방지를 위한 자동 모니터링.

동작 (v2 — 2026-06-05 사장님 부담 감소):
- 매 6시간 주기로 Binance 공식 changelog 페이지 GET 호출
- 본문 hash 와 Redis 에 저장된 이전 hash 비교
- 변경 감지 시:
  • Dedup 24h: 같은 페이지 이미 알림 보냈으면 skip (사장님 동일 알림 반복 부담 X)
  • Diff 추출: 이전 본문 vs 신규 본문의 변경된 라인 (추가/제거, 최대 15줄씩)
  • 영향 자동 평가: 핵심 키워드 매칭 → "⚠️ 영향 가능" vs "✓ 영향 없음 추정"
  • Telegram 알림에 모든 detail 포함 → 사장님이 URL 안 가도 즉시 판단

폴링 부담 최소화:
- 6시간 = 하루 4회 (Binance 측 부담 없음)
- HTTP GET 만 (인증 불필요)
- 30일 hash + body 캐시 TTL

🚨 Fix 585 (2026-12-20 사장님 「고쳐줘」): 빈 페이지를 정상으로 넘기던 결함.
- Binance 문서 사이트가 자동 접속 확인(HTTP 202 · 본문 0자 · x-amzn-waf-action)을 주면 옛 코드는
  빈 글끼리 비교해 영원히 「변경 없음」이었다 → 이제 읽기 실패로 보고 기준을 덮지 않는다.
- 변경 기준은 알림이 실제로 나간 뒤에만 새 본문으로 바꾼다. 전송 실패·24시간 중복 방지에 걸린 변경은
  사라지지 않고 다음 회차(또는 24시간 뒤)에 마지막으로 알린 본문과 비교해 다시 나온다.
  못 읽다가 막 복구된 회차에는 24시간을 기다리지 않고 바로 알린다.
- 계속 못 읽으면 「감시 안 됨」, 다시 읽히면 「감시 복구」 알림. 차단은 우회하지 않는다.
- 차단과 무관하게 읽히는 공식 GitHub 선물 커넥터 변경 기록을 감시 주소에 추가.
"""
from __future__ import annotations

import hashlib
import logging
from typing import Iterable

import requests

from app.core.redis_client import get_redis_client
from app.core.sentry import capture_strategy_event
from app.services.notification_service import NotificationService

logger = logging.getLogger(__name__)


# Binance 공식 changelog / 공지 페이지 (각각 hash 비교).
# 추가 가능: WebSocket Change Notice, REST API endpoints 등 자주 바뀌는 페이지.
_MONITORED_URLS: tuple[tuple[str, str], ...] = (
    (
        "binance_futures_changelog",
        "https://developers.binance.com/docs/derivatives/usds-margined-futures/CHANGELOG",
    ),
    (
        "binance_websocket_change_notice",
        "https://developers.binance.com/docs/derivatives/usds-margined-futures/websocket-market-streams/Important-WebSocket-Change-Notice",
    ),
    # Fix 585: 공식 선물 커넥터(파이썬) 변경 기록 — API 명세 변경이 커넥터에 반영된 뒤 올라온다(예고 공지는 아님).
    (
        "binance_futures_connector_changelog",
        "https://raw.githubusercontent.com/binance/binance-connector-python/master/clients/derivatives_trading_usds_futures/CHANGELOG.md",
    ),
)

_HASH_KEY_TPL = "binance_changelog:hash:{name}"
_BODY_KEY_TPL = "binance_changelog:body:{name}"
_ALERT_SENT_KEY_TPL = "binance_changelog:alert_sent:{name}"
_HASH_TTL_SEC = 86400 * 30  # 30일
_ALERT_DEDUP_SEC = 86400    # 24h — 같은 페이지 알림 dedup 기간

# Fix 585: 읽기 실패 추적
_FAIL_COUNT_KEY_TPL = "binance_changelog:fail_count:{name}"
_FAIL_TOLD_KEY_TPL = "binance_changelog:fail_told:{name}"        # 재알림 기간 동안만 남음
_FAIL_OPEN_KEY_TPL = "binance_changelog:fail_open:{name}"        # 실패를 알린 뒤 복구를 알릴 때까지 남음
_FAIL_OPEN_TTL_SEC = 86400 * 60  # 재알림 최대 간격(30일)보다 길게
_CYCLE_SLACK_SEC = 3600        # 표시가 회차보다 몇 초 늦게 생겨 다음 알림이 한 회차(6시간) 밀리는 것 방지
_EMPTY_HASH = hashlib.sha256(b"").hexdigest()
# system_settings 키 → (기본, 최소, 최대). 기본값은 Claude가 정함.
_S_FAIL_COUNT = ("binance_notice_fail_alert_count", 2, 1, 20)      # 연속 실패 몇 회부터 알릴지 (2회 = 첫 실패 6시간 뒤)
_S_REALERT_DAYS = ("binance_notice_fail_realert_days", 7, 1, 30)   # 계속 실패하면 며칠마다 다시 알릴지

# 2026-06-05 v2: 영향 자동 평가용 키워드 (소문자 매칭).
# diff 에 이 단어가 포함되면 = "⚠️ 영향 가능" 평가.
# 사장님이 alert 받자마자 우선순위 판단 가능 (URL 안 가도).
_IMPACT_KEYWORDS = (
    "endpoint", "deprecat", "listenkey", "breaking",
    "migration", "removed", "deleted", "discontinu", "blocked",
    "2026", "april 23", "no longer", "shutdown", "websocket",
    "userdatastream", "userstream",
)


def _fetch_page(url: str) -> tuple[str | None, str]:
    """페이지 GET → (본문, "") · 읽기 실패면 (None, 이유).

    Fix 585: 200 이 아니거나, WAF 확인 응답이거나, 본문이 비었으면 실패다.
    """
    try:
        r = requests.get(url, timeout=10, headers={"User-Agent": "binance-auto-trader/1.0"})
        waf = r.headers.get("x-amzn-waf-action")
        if waf is not None:
            reason = f"자동 접속 확인에 막힘 (HTTP {r.status_code}, {waf})"
        elif r.status_code != 200:
            reason = f"HTTP {r.status_code}"
        elif not r.text.strip():
            reason = "빈 페이지"
        else:
            return r.text, ""
    except Exception as e:
        reason = f"접속 오류 ({type(e).__name__})"
        logger.warning("[binance-monitor] fetch error url=%s err=%s", url, e)
    logger.warning("[binance-monitor] fetch failed url=%s reason=%s", url, reason)
    return None, reason


def _load_fail_settings() -> tuple[int, int]:
    """(알림까지 연속 실패 횟수, 재알림 일수). 못 읽거나 범위를 벗어나면 기본값."""
    specs = (_S_FAIL_COUNT, _S_REALERT_DAYS)
    values = [default for _, default, _, _ in specs]
    try:
        from app.core.database import SessionLocal
        from app.services.system_settings_service import SystemSettingsService
        db = SessionLocal()
        try:
            svc = SystemSettingsService(db)
            for i, (key, _, lo, hi) in enumerate(specs):
                try:
                    n = int(svc.get(key) or "")
                except ValueError:
                    continue
                if lo <= n <= hi:
                    values[i] = n
        finally:
            db.close()
    except Exception as e:
        logger.warning("[binance-monitor] settings unavailable, using defaults: %s", e)
    return values[0], values[1]


def _extract_diff(prev_text: str | None, cur_text: str) -> str:
    """이전 vs 신규 본문의 라인 단위 간단 diff (추가/제거된 줄). 최대 15줄씩."""
    if not prev_text:
        return "(이전 본문 없음 — 첫 비교)"

    # 라인 단위 set 차집합 (순서 무관 — set 기반)
    prev_lines = set(line.strip() for line in prev_text.splitlines() if line.strip())
    cur_lines = set(line.strip() for line in cur_text.splitlines() if line.strip())

    added = sorted(cur_lines - prev_lines)
    removed = sorted(prev_lines - cur_lines)

    diff_parts = []
    if added:
        diff_parts.append(f"**+ 추가됨 ({len(added)}줄):**")
        for line in added[:15]:
            # 너무 긴 줄은 잘림 (Telegram 메시지 크기 제한 대비)
            diff_parts.append(f"  + {line[:180]}")
        if len(added) > 15:
            diff_parts.append(f"  ... 외 {len(added) - 15}줄")
    if removed:
        diff_parts.append(f"**- 제거됨 ({len(removed)}줄):**")
        for line in removed[:15]:
            diff_parts.append(f"  - {line[:180]}")
        if len(removed) > 15:
            diff_parts.append(f"  ... 외 {len(removed) - 15}줄")

    return "\n".join(diff_parts) if diff_parts else "(라인 단위 변경 없음 — HTML 메타 변경 가능성)"


def _assess_impact(diff_text: str) -> tuple[bool, list[str]]:
    """diff 에 영향 키워드 매칭 → (영향 가능 여부, 매칭 키워드 list)."""
    diff_lower = diff_text.lower()
    matched = sorted(set(kw for kw in _IMPACT_KEYWORDS if kw in diff_lower))
    return bool(matched), matched


def run_binance_changelog_monitor_once() -> None:
    """1회 실행: 모든 모니터 대상 URL 의 hash 비교 + 변경 감지 시 Telegram 알림.

    scheduler 가 매 6시간 호출. 첫 실행은 hash 만 저장하고 알림 X (false alarm 방지).

    v2 보강:
    - 본문도 Redis 에 저장 (diff 계산용)
    - Dedup 24h: 같은 페이지 알림 반복 방지
    - 알림 메시지에 diff + 영향 평가 포함
    Fix 585: 못 읽은 페이지는 기준을 그대로 두고, 계속되면 알린다. 다시 읽히면 복구 알림.
    """
    try:
        redis = get_redis_client()
    except Exception as e:
        logger.warning("[binance-monitor] redis unavailable: %s", e)
        return

    # 변경 detail 모음: (name, url, diff, has_impact, matched_keywords)
    changes_detected: list[tuple[str, str, str, bool, list[str]]] = []
    new_bodies: dict[str, str] = {}                # 알림이 나간 뒤 기준으로 삼을 본문
    failed: list[tuple[str, str, str, int]] = []   # (name, url, 이유, 연속 실패 횟수)
    recovered: list[tuple[str, str]] = []

    for name, url in _MONITORED_URLS:
        body, reason = _fetch_page(url)
        try:
            if body is None:
                failed.append((name, url, reason, _record_failure(redis, name)))
                continue
            was_failing = bool(redis.get(_FAIL_COUNT_KEY_TPL.format(name=name)))
            redis.delete(_FAIL_COUNT_KEY_TPL.format(name=name))
            if redis.get(_FAIL_OPEN_KEY_TPL.format(name=name)):
                recovered.append((name, url))
            change = _find_change(redis, name, url, body, skip_dedup=was_failing)
            if change:
                changes_detected.append(change)
                new_bodies[name] = body
        except Exception as e:
            logger.warning("[binance-monitor] redis failed name=%s err=%s", name, e)

    if failed:
        _notify_failures(redis, failed)
    if recovered:
        _notify_recovered(redis, recovered)
    if changes_detected and _notify_changes(changes_detected):
        for name, body in new_bodies.items():
            try:
                _store_baseline(redis, name, body, alerted=True)
            except Exception as e:
                logger.warning("[binance-monitor] baseline write failed name=%s err=%s", name, e)


def _record_failure(redis, name: str) -> int:
    """연속 실패 횟수 +1. 마지막 정상 기준은 만료되지 않게 연장만 한다(덮어쓰지 않음)."""
    _extend_baseline(redis, name)
    count_key = _FAIL_COUNT_KEY_TPL.format(name=name)
    count = int(redis.incr(count_key))
    redis.expire(count_key, _HASH_TTL_SEC)
    return count


def _extend_baseline(redis, name: str) -> None:
    redis.expire(_HASH_KEY_TPL.format(name=name), _HASH_TTL_SEC)
    redis.expire(_BODY_KEY_TPL.format(name=name), _HASH_TTL_SEC)


def _body_hash(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _store_baseline(redis, name: str, body: str, *, alerted: bool = False) -> None:
    """해시·본문(·24h 중복 방지 표시)을 한 트랜잭션으로 저장 — 둘이 어긋나면 엉뚱한 diff 가 나온다."""
    pipe = redis.pipeline(transaction=True)
    pipe.set(_HASH_KEY_TPL.format(name=name), _body_hash(body), ex=_HASH_TTL_SEC)
    pipe.set(_BODY_KEY_TPL.format(name=name), body, ex=_HASH_TTL_SEC)
    if alerted:
        pipe.set(_ALERT_SENT_KEY_TPL.format(name=name), "1", ex=_ALERT_DEDUP_SEC - _CYCLE_SLACK_SEC)
    pipe.execute()


def _find_change(
    redis, name: str, url: str, cur_body: str, *, skip_dedup: bool = False,
) -> tuple[str, str, str, bool, list[str]] | None:
    """기준과 비교. 알릴 변경이 있으면 detail, 없으면 None. 기준 저장은 첫 실행 때만 한다."""
    prev_hash = redis.get(_HASH_KEY_TPL.format(name=name))
    prev_body = redis.get(_BODY_KEY_TPL.format(name=name))
    prev_hash = prev_hash.decode() if isinstance(prev_hash, bytes) else prev_hash
    prev_body = prev_body.decode() if isinstance(prev_body, bytes) else prev_body

    # Fix 585: 옛 코드가 빈 페이지를 기준으로 저장해 둔 경우도 「기준 없음」이다.
    blank_baseline = prev_hash == _EMPTY_HASH or (prev_body is not None and not prev_body.strip())
    if prev_hash is None or blank_baseline:
        _store_baseline(redis, name, cur_body)
        logger.info("[binance-monitor] baseline stored name=%s blank_before=%s", name, blank_baseline)
        return None

    _extend_baseline(redis, name)  # 30일 유지
    if prev_hash == _body_hash(cur_body):
        return None
    if not skip_dedup and redis.get(_ALERT_SENT_KEY_TPL.format(name=name)):
        # Dedup 24h: 기준을 그대로 둬서 24시간 뒤 한 번에 알린다 (사장님 부담 감소 + 변경 유실 방지)
        logger.info("[binance-monitor] CHANGE DETECTED, held by 24h dedup name=%s", name)
        return None

    diff = _extract_diff(prev_body, cur_body)
    has_impact, matched_keywords = _assess_impact(diff)
    logger.warning(
        "[binance-monitor] CHANGE DETECTED name=%s url=%s impact=%s keywords=%s",
        name, url, has_impact, matched_keywords,
    )
    return name, url, diff, has_impact, matched_keywords


def _notify_failures(redis, failed: list[tuple[str, str, str, int]]) -> None:
    """연속 실패가 문턱을 넘은 페이지를 한 건으로 알린다. 실제로 전송됐을 때만 「알렸음」을 남긴다."""
    threshold, realert_days = _load_fail_settings()
    try:
        due = [f for f in failed
               if f[3] >= threshold and not redis.get(_FAIL_TOLD_KEY_TPL.format(name=f[0]))]
    except Exception as e:
        logger.warning("[binance-monitor] fail marker read failed: %s", e)
        return
    if not due:
        return
    lines = ["Binance 공지 페이지를 읽지 못하고 있습니다. 아래 페이지는 지금 변경이 있어도 알림이 오지 않습니다.", ""]
    for name, url, reason, count in due:
        lines += [f"📄 {name}", f"   {url}", f"   이유: {reason} · 연속 {count}회", ""]
    lines += [
        "확인: 위 주소를 브라우저로 열어 최근 변경을 직접 봐 주세요.",
        f"계속 못 읽으면 {realert_days}일마다 다시 알리고, 다시 읽히면 복구 알림을 보냅니다.",
    ]
    if not _send_alert(f"🔕 [Binance 공지 감시 안 됨] {len(due)}건", "\n".join(lines)):
        return
    for name, *_ in due:
        try:
            pipe = redis.pipeline(transaction=True)
            pipe.set(_FAIL_TOLD_KEY_TPL.format(name=name), "1", ex=realert_days * 86400 - _CYCLE_SLACK_SEC)
            pipe.set(_FAIL_OPEN_KEY_TPL.format(name=name), "1", ex=_FAIL_OPEN_TTL_SEC)
            pipe.execute()
        except Exception as e:
            logger.warning("[binance-monitor] fail marker write failed name=%s err=%s", name, e)


def _notify_recovered(redis, recovered: list[tuple[str, str]]) -> None:
    """못 읽는다고 알렸던 페이지가 다시 읽힘. 전송이 실패하면 표시를 남겨 다음 회차에 다시 보낸다."""
    lines = ["Binance 공지 페이지를 다시 읽고 있습니다. 못 읽던 동안 바뀐 내용이 있으면 변경 알림이 따로 옵니다.",
             "(변경 알림이 없고 마지막 정상 본문도 없던 페이지라면 최근 변경을 한 번 직접 봐 주세요.)", ""]
    lines += [f"📄 {name}\n   {url}" for name, url in recovered]
    if not _send_alert(f"🔔 [Binance 공지 감시 복구] {len(recovered)}건", "\n".join(lines)):
        return
    for name, _ in recovered:
        try:
            redis.delete(_FAIL_TOLD_KEY_TPL.format(name=name), _FAIL_OPEN_KEY_TPL.format(name=name))
        except Exception as e:
            logger.warning("[binance-monitor] fail marker clear failed name=%s err=%s", name, e)


def _send_alert(title: str, body: str) -> bool:
    """Telegram 전송. 실제로 나갔을 때만 True (전송 실패는 예외 없이 send_status=FAILED 로 온다)."""
    try:
        from app.core.database import SessionLocal
        db = SessionLocal()
        try:
            sent = NotificationService(db).send_system_alert(title=title, body=body).send_status == "SENT"
        finally:
            db.close()
        if not sent:
            logger.error("[binance-monitor] alert not delivered title=%s", title)
        return sent
    except Exception as e:
        logger.exception("[binance-monitor] alert send failed: %s", e)
        try:
            capture_strategy_event(
                f"Binance changelog alert send failed: {e}",
                level="error",
                tags={"event_type": "BINANCE_MONITOR_ALERT_FAIL"},
            )
        except Exception:
            pass
        return False


def _notify_changes(changes: Iterable[tuple[str, str, str, bool, list[str]]]) -> bool:
    """변경 감지된 페이지 목록 → Telegram 알림 1건 (diff + 영향 평가 포함). 실제 전송 여부 반환."""
    items = list(changes)
    if not items:
        return False
    per_page = min(1500, 2500 // len(items))  # 전송 함수가 4000자에서 자른다: 안내문까지 합쳐 그 안에 들게

    # 영향 평가 — 하나라도 영향 가능 = 전체 알림 헤더에 ⚠️
    any_impact = any(has_impact for _, _, _, has_impact, _ in items)
    icon = "⚠️" if any_impact else "ℹ️"
    title = f"{icon} [Binance API 변경 감지] {len(items)}건"

    body_lines = [
        "Binance 공식 문서 변경 감지 (자동 모니터링 v2 — dedup 24h + diff 분석).",
        "",
    ]

    for name, url, diff, has_impact, matched_keywords in items:
        impact_label = (
            f"⚠️ **영향 가능** (키워드: {', '.join(matched_keywords[:5])})"
            if has_impact
            else "✓ 영향 없음 추정 (핵심 키워드 매칭 0)"
        )
        body_lines.extend([
            f"━━━━━━━━━━━━━━━━━━━━━━",
            f"📄 **{name}**",
            f"   {url}",
            f"   {impact_label}",
            "",
            "**변경 내용:**",
            diff[:per_page],
            "",
        ])

    body_lines.extend([
        "━━━━━━━━━━━━━━━━━━━━━━",
        "**확인 절차:**",
        "1. 위 「변경 내용」 검토 — endpoint/listenKey/deprecation 단어 주목",
        "2. ⚠️ 영향 가능 표시 → URL 직접 방문 + breaking change 확인 + 코드 변경",
        "3. ✓ 영향 없음 추정 → 단순 텍스트 정리/오타 가능성 (지나가도 OK)",
        "",
        "💡 같은 페이지 = 24h 안에 1번만 알림 (반복 부담 X).",
        "💡 2026-04-23 같은 사고 재발 방지용 자동 모니터링.",
    ])

    sent = _send_alert(title, "\n".join(body_lines))
    if sent:
        logger.info(
            "[binance-monitor] alert sent: %d page(s), any_impact=%s",
            len(items), any_impact,
        )
    return sent


if __name__ == "__main__":
    # 수동 1회 실행 (디버그)
    import sys
    logging.basicConfig(level=logging.INFO)
    run_binance_changelog_monitor_once()
    sys.exit(0)
