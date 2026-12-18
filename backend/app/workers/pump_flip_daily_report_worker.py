"""🧪 Fix 551 급등 정점 1번·3번 그림자 하루 보고 워커 (2026-12-15 사장님 「1번 3번 그림자 결과 매일 알려줘」).

매일 KST 09:20(scheduler_runner). pump_flip_trades 의 1번(cfm4hg2)·3번(cfm4hh2) 행을 읽기만 하고 텔레그램 한 통.
설정: pumpflip_shadow_report ('1' 기본 · '0'/'off' = 보내지 않음) · pumpflip_shadow_report_since_ms (누적 시작 · 기본 = 그림자 전환 시각).
🧪 Fix 559: 극단적 이탈 SHORT(xdsA·xdsC·xdsA0·xdsB) 행 전부도 같은 보고 맨 아래에.
🧪 Fix 553: 비트코인 약세 SHORT(bwk1·bwk0) 행 전부 + 오늘 비트코인 국면(Redis btcweak:last 읽기, 없으면 생략)을 같은 보고에 덧붙인다.
🚫 주문·인스턴스·설정 쓰기 없음. 예외는 밖으로 던지지 않는다.
"""
from __future__ import annotations

import logging

from app.core.database import SessionLocal
from app.services import pump_flip_daily_report as R
from app.workers import pump_flip_worker as W

logger = logging.getLogger(__name__)
TITLE = "🧪 그림자 하루 결과 — 급등 정점 1번·3번 · 비트코인 약세 · 극단적 이탈 · 거래량 폭발 윗꼬리 4H·1H SHORT (주문 없음)"


def _regime(now_ms: int) -> int | None:
    """Fix 552 워커가 남긴 오늘 국면. 하루 넘게 묵었거나 읽기 실패면 None."""
    try:
        import json

        from app.core.redis_client import get_redis_client
        raw = get_redis_client().get("btcweak:last")
        d = json.loads(raw) if raw else {}
        g, at = d.get("regime"), d.get("at")
        ok_g = type(g) is int and g in (-1, 0, 1)                            # true/false 는 국면이 아니다
        ok_at = type(at) is int and 0 <= now_ms - at < R.DAY_MS               # 미래 시각·하루 넘은 값은 안 씀
        return g if ok_g and ok_at else None
    except Exception:  # noqa: BLE001
        return None


def _ms(dt) -> int | None:
    return int(dt.timestamp() * 1000) if dt is not None else None


def _row(x) -> dict:
    return {"mode": x.mode, "symbol": x.symbol, "side": x.side, "entry_ts": int(x.entry_ts), "entry_price": x.entry_price,
            "status": x.status, "exit_reason": x.exit_reason, "roi_pct": x.roi_pct, "closed_at": _ms(x.closed_at), "opened_at": _ms(x.opened_at)}


def run_pump_flip_daily_report_once(now_ms: int | None = None) -> dict:
    from datetime import datetime, timezone

    from sqlalchemy import or_, select

    from app.models.pump_flip_trade import PumpFlipTrade as Row
    try:
        now_ms = now_ms or W._now_ms()
        with SessionLocal() as db:
            if W._setting(db, "pumpflip_shadow_report", "1").lower() in ("0", "off", "false", "no"):
                return {"ok": True, "sent": False, "why": "꺼짐", "n_rows": 0}
            raw = W._setting(db, "pumpflip_shadow_report_since_ms", str(R.SINCE_DEFAULT_MS))
            try:
                since = int(raw)
            except ValueError:
                since = R.SINCE_DEFAULT_MS
            lo = datetime.fromtimestamp((now_ms - R.DAY_MS) / 1000, timezone.utc)
            q = select(Row).where(or_(
                Row.mode.in_(tuple(R.MODES_B)),                                   # 비트코인 약세 SHORT = 처음부터 누적(행 수 적음)
                Row.mode.in_(tuple(R.MODES_X)),                                   # 🧪 Fix 559 극단적 이탈 SHORT = 처음부터 누적
                Row.mode.in_(tuple(R.MODES_V)),                                   # 🧪 Fix 560 거래량 폭발 윗꼬리 SHORT = 처음부터 누적
                Row.mode.in_(tuple(R.MODES_H)),                                   # 🧪 Fix 561 1시간봉 거래량 ×30 = 처음부터 누적
                Row.mode.in_(tuple(R.MODES_T)),                                   # 🧪 Fix 569 급등 꺾임 4갈래 = 처음부터 누적(대기 행 tpk7w·tpkBw 는 빼고)
                Row.mode.in_(tuple(R.MODES)) & or_(Row.status == "OPEN", Row.closed_at >= lo, Row.entry_ts >= min(since, now_ms - R.DAY_MS))))
            rows = [_row(x) for x in db.execute(q).scalars().all()]
            text = R.build_report(rows, now_ms, since, regime=_regime(now_ms))
            try:                                                                  # 🔎 Fix 564: 어제 감시 누락 감사 한 줄을 맨 위에
                from app.workers.scan_coverage_worker import audit_line
                ln = audit_line(now_ms)
                if ln:
                    text = (ln + "\n" + text)[:4096]
            except Exception:  # noqa: BLE001 — 감사 줄이 보고를 막지 않게
                pass
            from app.services.notification_service import NotificationService
            NotificationService(db).send_system_alert(title=TITLE, body=text)
            logger.info("[Fix551·553] 그림자 하루 보고 보냄 · 행 %d", len(rows))
            return {"ok": True, "sent": True, "n_rows": len(rows)}
    except Exception as e:  # noqa: BLE001 — 보고 실패가 스케줄러를 멈추지 않게
        logger.error("[Fix551] 그림자 하루 보고 실패: %s", type(e).__name__, exc_info=True)
        return {"ok": False, "sent": False, "why": type(e).__name__, "n_rows": 0}
