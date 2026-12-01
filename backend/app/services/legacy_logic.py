"""기존 자동 로직 감추기 (Fix 499 · 2026-12-01 사장님 「기존로직을 삭제보다는 감출수 있게 해줘 기본 감춰주고」).

지우지 않고 감춘다. 스위치 하나 `legacy_logic_visible` (기본 "0" = 감춤):
  · 감춤이면 아래 잡은 스케줄러가 실행하지 않는다(코드·설정·DB 그대로 — 1 로 바꾸면 다음 회차부터 다시 돈다).
  · 화면의 기존 로직 카드(data-legacy)도 감춘다.
감추지 않는 것: 사장님이 만든 인스턴스에 작용하는 잡(재진입 auto_reentry · 수익 추가 success_pyramiding · OBV 재시작 ladder_restart ·
  심볼 관리 managed_symbols · 예약 실행 scheduled_entry · 일목 예약 ichikijun_exit/board · 단계 진행 stage_trigger ·
  세력 배지 pump_profile · EMA 눌림 알림 emapb_watch) · 주문·익절·손절·점검 인프라 · 가상매매 엔진 · 새 급등 정점 그림자(pump_flip).
판정이 남은 분석 잡(운영팀 성적표 · 판정 보고서 · 방향 엔진 · 일목 실험실)은 12/15 판정 뒤(12/16 UTC 부터) 감춘다.
분류 근거: 12/01 워커 조사(잡마다 수동 인스턴스 영향 · import 관계) — docs/spec/LEGACY_HIDE_2026-12-01.md
"""
from __future__ import annotations

import time
from datetime import datetime, timezone

SETTING_KEY = "legacy_logic_visible"

LEGACY_JOBS: frozenset[str] = frozenset({
    # 자동 진입 · 신호 알림
    "reentry_alert", "pump_bb_watcher", "realtime_watchlist", "realtime_reentry", "long_bottom_detector",
    "auto_long_at_bottom", "unified_15m_entry", "pump_split", "bb_mid_line", "resistance_reversal", "auto_short_at_top",
    "surge_peak_ladder", "external_strategies", "bb_swing", "rule_families", "pump_top_detector",
    "pump_dump_early_detector", "bb_upper_breakout_short", "macd_reversal_15m", "peak_break_reversal",
    # 전략 제안 팀 · 패턴 학습 · 실패 분석
    "suggestion_daily_predict", "suggestion_cleanup", "suggestion_auto_execute", "daily_briefing",
    "pattern_learning", "chart_pattern_scan", "failure_pattern_analyzer",
})
LEGACY_JOBS_AFTER_VERDICT: frozenset[str] = frozenset({"strategy_council", "verdict_report", "direction_engine", "ichikijun_lab"})
VERDICT_DONE_MS = int(datetime(2026, 12, 16, tzinfo=timezone.utc).timestamp() * 1000)

_CACHE: dict = {"t": 0.0, "v": False}
_TTL = 60.0


def parse_visible(raw) -> bool:
    """명시적 참(1/true/on/yes — 대소문자·공백 무시)만 보임. None·빈 값·이상값은 감춤(fail-closed)."""
    return raw is not None and str(raw).strip().lower() in ("1", "true", "on", "yes")


def _read_visible() -> bool:
    from app.core.database import SessionLocal
    from app.services.system_settings_service import SystemSettingsService
    with SessionLocal() as db:
        v = SystemSettingsService(db).get(SETTING_KEY)
    return parse_visible(v)


def is_visible(now: float | None = None) -> bool:
    """감춤 스위치 (60초 캐시). 읽기 실패면 감춤으로 본다(기본값과 같음)."""
    now = time.time() if now is None else now
    if now - _CACHE["t"] < _TTL:
        return _CACHE["v"]
    try:
        v = _read_visible()
    except Exception:          # noqa: BLE001
        v = False
    _CACHE.update(t=now, v=v)
    return v


def hidden_jobs(now_ms: int) -> frozenset[str]:
    return LEGACY_JOBS | (LEGACY_JOBS_AFTER_VERDICT if now_ms >= VERDICT_DONE_MS else frozenset())


def should_skip(job_name: str, now_ms: int | None = None, visible: bool | None = None) -> bool:
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    if job_name not in hidden_jobs(now_ms):
        return False
    return not (is_visible() if visible is None else visible)
