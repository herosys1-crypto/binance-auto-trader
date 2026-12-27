"""Fix 508 (2026-12-03 사장님 「Fix 508 바로 개발해줘」) — 자동 실주문 가족의 「만들고 시작 안 함」 막기.

사건: 급등 정점 첫 실주문 #4665(EVAAUSDT LONG · 12/02 12:01 UTC)가 인스턴스만 만들어지고 1단계 주문이 나가지 않았다.
  create_strategy_instance 는 WAITING 으로 만들기만 한다 — 진입은 ExecutionService.start_stage1 을 따로 불러야 한다
  (사람은 「시작」 버튼, 다른 자동 가족은 생성 직후 호출). WAITING 은 ACTIVE_LIKE 가 아니어서 단계 워커도 집어가지 않는다.
  세력 펌프·덤프 SHORT 실주문(pump_dump_short_live)도 같은 구멍(「엔진 주기에 나간다」는 주석은 틀렸다).

이 모듈 = 두 가족이 생성·표식 직후 부르는 공용 도우미(판정 없음 — 이미 정한 진입을 실행만 한다):
  start_or_stop  : 1단계 시장가 시작. 실패하면 주문 기록이 없을 때만 멈춤·보관(모든 가족의 같은 종목을 막지 않게),
                   주문 기록이 있으면 멈추지 않고 사람 확인(거래소 포지션이 남았을 수 있다 — 대사 워커가 맞춘다).
  find_unstarted : 「자동 출처인데 N분 넘게 WAITING · 주문 0」 감시(두 번 다시 조용히 묻히지 않게).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

logger = logging.getLogger(__name__)
FIX = "Fix508"
WATCH_ORIGINS = ("auto_pumpflip", "auto_pds", "auto_pumpflip4hx", "auto_pumpflipi4", "auto_npl")   # Fix 544 i4 · 생성 직후 시작을 이 모듈로 하는 가족 (Fix 526 4hx)
UNSTARTED_MIN = 10                              # Claude가 정함 — 생성 뒤 이 분이 지나도 WAITING·주문 0 이면 알림


def _exec_for(db, account_id: int):
    from app.core.crypto import decrypt_text
    from app.models.exchange_account import ExchangeAccount
    from app.services.execution_service import ExecutionService
    acc = db.get(ExchangeAccount, account_id)
    if acc is None:
        raise ValueError(f"거래소 계정 #{account_id} 없음")
    return ExecutionService(db, api_key=decrypt_text(acc.api_key_enc), api_secret=decrypt_text(acc.api_secret_enc),
                            is_testnet=acc.is_testnet)


def order_sent(db, strategy_id: int) -> bool:
    """이 인스턴스의 주문 기록이 하나라도 있나. 조회 실패 = 있다고 본다(살아 있을지 모르는 포지션을 멈춤으로 숨기지 않게)."""
    try:
        from sqlalchemy import func, select
        from app.models.order import Order
        return (db.execute(select(func.count()).select_from(Order).where(Order.strategy_instance_id == strategy_id)).scalar() or 0) > 0
    except Exception as e:  # noqa: BLE001
        logger.warning("[%s] #%s 주문 기록 조회 실패 = 있음으로 간주: %s", FIX, strategy_id, e)
        return True


def exchange_has_position(ex, symbol: str, side: str) -> bool:
    """거래소에 이 종목·방향(또는 단방향 BOTH) 포지션이 있나. 조회 실패 = 있다고 본다.
    주문 행은 거래소 응답 뒤에야 쓰인다 — 응답 전 끊김(체결됐는데 예외)이면 DB 엔 흔적이 없다(교차 감사 치명 지적)."""
    try:
        rows = ex.client.get_position_risk(symbol=symbol)
        rows = rows if isinstance(rows, list) else [rows]
        for r in rows:
            if str(r.get("symbol")) != symbol or str(r.get("positionSide") or "BOTH").upper() not in (side.upper(), "BOTH"):
                continue
            if abs(float(r.get("positionAmt") or 0)) > 0:
                return True
        return False
    except Exception as e:  # noqa: BLE001
        logger.warning("[%s] %s 포지션 조회 실패 = 있음으로 간주: %s", FIX, symbol, e)
        return True


def _mark(db, si, code: str, msg: str) -> None:
    """멈추지 않고 표시만(확인 필요) — 상태는 그대로."""
    try:
        si.last_error_code = code
        si.last_error_message = str(msg)[:500]
        db.commit()
    except Exception:  # noqa: BLE001
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass


def _stop_unstarted(db, si, code: str, msg: str) -> bool:
    """멈췄으면 True. 포지션 수량이 있거나 저장 실패면 False(멈추지 않음)."""
    try:
        db.refresh(si)
        if getattr(si, "current_position_qty", None):
            logger.critical("[%s] 시작 실패인데 포지션 수량 있음 — 멈추지 않음(사람 확인): %s", FIX, msg)
            return False
        si.status = "STOPPED"
        si.is_archived = True
        si.last_error_code = code
        si.last_error_message = str(msg)[:500]
        db.commit()
        return True
    except Exception as e:  # noqa: BLE001
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        logger.critical("[%s] 시작 실패 뒤 멈춤도 실패 — 사람 확인: %s / %s", FIX, msg, e)
        return False


def start_or_stop(db, si, account_id: int, *, code: str,
                  exec_factory: Callable[[Any, int], Any] | None = None) -> tuple[str, str]:
    """1단계 시장가 시작. 반환 (결과, 사유): started · unconfirmed(주문 기록 있음 → 확인 필요) · stopped(주문 없이 멈춤).
    예외를 밖으로 던지지 않는다."""
    try:                                # rollback 뒤 만료된 객체를 다시 읽다 DB 오류가 나지 않게 먼저 꺼내 둔다(Gemini 심판)
        sid, sym, side = si.id, str(getattr(si, "symbol", "")), str(getattr(si, "side", ""))
    except Exception as e:  # noqa: BLE001 — 주문 전이라 돈은 안 나갔다 · 인스턴스는 10분 감시가 알린다
        return "unconfirmed", f"인스턴스 읽기 실패: {type(e).__name__}"
    ex = None
    try:
        ex = (exec_factory or _exec_for)(db, account_id)
        ex.start_stage1(sid, force_market=True)
        return "started", ""
    except Exception as e:  # noqa: BLE001 — 킬스위치·전면 중단·하루 최대·24h 변동 게이트·거래소 거절·응답 끊김 등
        why = f"{type(e).__name__}: {str(e)[:200]}"
    try:
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        if order_sent(db, sid) or (ex is not None and exchange_has_position(ex, sym, side)):
            # 주문 흔적이 있거나 거래소에 같은 방향 포지션이 있거나 확인할 수 없음 → 멈추지 않는다(살아 있는 포지션을 숨기지 않게)
            _mark(db, si, code.replace("FAILED", "UNCONFIRMED"), f"[{FIX}] 1단계 결과 불명 — 사람 확인: {why}")
            logger.critical("[%s] 🚨 #%s %s %s 1단계 결과 불명 — 멈추지 않음(대사 워커·사람 확인): %s", FIX, sid, sym, side, why)
            return "unconfirmed", why
        if _stop_unstarted(db, si, code, f"[{FIX}] 1단계 시작 실패 → 주문 없이 멈춤: {why}"):
            logger.warning("[%s] ⛔ #%s 1단계 시작 실패 → 멈춤: %s", FIX, sid, why)
            return "stopped", why
        return "unconfirmed", why + " (멈춤 저장 실패·포지션 수량 있음 — 사람 확인)"
    except Exception as e2:  # noqa: BLE001 — 실패 처리 자체가 깨져도 밖으로 던지지 않는다(멈추지 않은 쪽 = 안전 쪽)
        logger.critical("[%s] #%s 시작 실패 처리 중 오류 — 사람 확인: %s / %s", FIX, sid, why, e2)
        return "unconfirmed", f"{why} · 처리 오류 {type(e2).__name__}"


def find_unstarted(db, now: datetime | None = None, minutes: int = UNSTARTED_MIN) -> list[dict]:
    """자동 출처(WATCH_ORIGINS) 인스턴스 중 생성 뒤 minutes 분 넘게 WAITING · 보관 안 됨 · 주문 0 인 것."""
    from sqlalchemy import func, select
    from app.models.order import Order
    from app.models.strategy_instance import StrategyInstance as SI
    now = now or datetime.now(timezone.utc)
    n_orders = select(func.count()).select_from(Order).where(Order.strategy_instance_id == SI.id).scalar_subquery()
    rows = db.execute(select(SI.id, SI.symbol, SI.side, SI.entry_origin, SI.created_at).where(
        SI.status == "WAITING", SI.is_archived.is_(False), SI.entry_origin.in_(WATCH_ORIGINS),
        SI.created_at <= now - timedelta(minutes=minutes), n_orders == 0)).all()
    return [{"id": r[0], "symbol": r[1], "side": r[2], "origin": r[3], "created_at": r[4].isoformat() if r[4] else None}
            for r in rows]


def alert_unstarted(db, r=None) -> list[dict]:
    """find_unstarted 결과를 텔레그램으로(인스턴스마다 1번 · Redis 7일 표식). 판정·주문은 하지 않는다."""
    try:
        rows = find_unstarted(db)
    except Exception as e:  # noqa: BLE001
        logger.warning("[%s] 시작 안 된 자동 인스턴스 점검 실패: %s", FIX, e)
        return []
    new = []
    for x in rows:
        try:
            if r is not None and not r.set(f"autostart:alerted:{x['id']}", "1", nx=True, ex=7 * 86_400):
                continue
        except Exception:  # noqa: BLE001
            pass
        new.append(x)
    if new:
        try:
            from app.services.notification_service import NotificationService
            body = "\n".join(f"#{x['id']} {x['symbol']} {x['side']} ({x['origin']}) — 만든 뒤 {UNSTARTED_MIN}분 넘게 대기·주문 0"
                             for x in new)
            NotificationService(db).send_system_alert(title="🚨 자동 실주문 인스턴스가 시작되지 않음 (Fix 508)",
                                                      body=body + "\n→ 관제실/카드에서 확인 후 중지하세요(신호 창이 지났으면 시작하지 않음).")
            db.commit()
        except Exception as e:  # noqa: BLE001
            logger.warning("[%s] 알림 실패: %s", FIX, e)
    return new
