"""📐 Fix 548 급등 정점 1번·3번 「포지션 확장」 — 실주문 (2026-12-14 사장님).

사장님 원문: 「처음 포지션 진입 1000을 하고 … -58%정도에 내가 생각하는 포지션확장의 개념의 증거금 500을 넣고 그러면 전체포지션이 1500이되고
  여기서 -60%되면 우리 시스템이 손절청산을 하고 수익일 발생하면 tp1 25%부터 수익을 분할해서 익절」 · 「이걸로 개발해서 자동매매를 진행해줘」

방법 = 단계(2단계 계획)가 아니라 **1단계 인스턴스 + 포지션 추가(수량) 한 번**. 단계로 만들면 손절이 「다음 단계 남음」으로 잠기고, 단계 정리(Fix 304)가
  기존 물량을 먼저 닫고, 지표 게이트가 막는다. 「증거금 추가」도 쓰지 않는다 — 그 기록이 있으면 우리 손절이 꺼진다(Fix 492).
언제 = 손절·익절 판정 주기(15초) 안에서 **손절 판정 바로 앞**. 손절은 늘 살아 있다 — 확장이 안 되면 같은 회차에 원래 손절(첫 진입 증거금의 60%)이 판정한다.

불변식(tests/properties/test_pbt_pump_extend.py):
  E1 한 인스턴스에 한 번만. 주문 **전에** 「보냄」을 저장하고, 결과를 모르면 다시 보내지 않는다.
  E2 ROI 가 [−max_roi, −roi] 안이고 첫 익절 전이며 사람이 손대지 않은(수량·자본이 첫 진입 그대로) SHORT 만.
  E3 추가 금액 = 첫 진입 증거금 × part — 그래서 최악 손실 = 첫 증거금 × (1+part) × 손절%.
  E4 실패·예외가 손절을 막지 않는다. 주문 결과를 못 읽은 때만 SETTLE_SEC 까지 손절 판정을 미룬다(옛 평단으로 잘못 닫지 않게).
복제(서브계정) 자식도 자기 행·자기 증거금 비율로 똑같이 돈다(부모 확장을 따라가는 게 아니라 각자 판정).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

logger = logging.getLogger(__name__)
FIX = "Fix548"
SIGNALS = frozenset({"pumpflip", "pumpflipi4"})
# 아래 숫자는 Claude가 정함
FILL_TOL = Decimal("0.10")             # 수량×평단÷배수 와 첫 진입 증거금의 차이 허용(진입가 이탈 3%·수량 단위 내림) — 이보다 크면 계획과 다른 포지션
SAME_TOL = Decimal("0.002")            # 사람이 손댔는지: 지금 수량 = 첫 진입 주문 수량 · 총자본 = 첫 진입 증거금 (반올림 오차만 허용)
SETTLE_SEC = 60                        # 주문은 나갔는데 거래소 포지션을 아직 못 읽었을 때 손절 판정을 미루는 최대 시간
MAX_TRIES = 5                          # 확실히 거절된 주문의 연속 재시도(15초 간격) — 그 뒤엔 1시간 쉰다
REST_SEC = 3600
UNKNOWN_CODES = frozenset({-1000, -1001, -1006, -1007})      # 거래소가 「처리됐는지 모름」이라고 답하는 오류


def _d(v: Any) -> Decimal:
    try:
        d = Decimal(str(v if v is not None else 0))
    except Exception:  # noqa: BLE001
        return Decimal("0")
    return d if d.is_finite() else Decimal("0")


def meta_for(ext: dict | None) -> dict | None:
    """live_params 의 확장 설정 → 인스턴스에 박아 둘 계획(만든 뒤 설정을 바꿔도 이 인스턴스는 그대로). 금액 0 = 계획 없음."""
    if not ext or not ext.get("part"):
        return None
    return {"part": float(ext["part"]), "roi": float(ext["roi"]), "max_roi": float(ext["max_roi"]), "state": "wait", "tries": 0}


def roi_of(side: str, avg: Decimal, mark: Decimal, lev: Decimal) -> Decimal:
    diff = (avg - mark) if side == "SHORT" else (mark - avg)
    return diff / avg * 100 * lev


def first_capital(si: Any) -> Decimal:
    """첫 진입 증거금 = 1단계 계획 자본(복제 자식은 자기 비율로 이미 줄어 있다)."""
    p = next((x for x in (si.stage_plans or []) if x.stage_no == 1), None)
    return _d(getattr(p, "planned_capital", None))


def entry_qty(db, si: Any) -> Decimal:
    """첫 진입(1단계) 주문 수량 합 — 사람이 더 넣거나 일부 닫으면 지금 수량이 이것과 달라진다. 기록이 없으면 0 = 확장 안 함."""
    from app.models.order import Order
    rows = db.query(Order.orig_qty, Order.executed_qty, Order.status).filter(Order.strategy_instance_id == si.id, Order.purpose == "ENTRY", Order.stage_no == 1).all()
    return sum((_d(e) if str(s or "").upper() in ("CANCELED", "CANCELLED", "EXPIRED", "REJECTED") else _d(q) for q, e, s in rows), Decimal("0"))


def decide(ext: dict, *, side: str, status: str, stage: int, roi: Decimal, qty: Decimal, avg: Decimal, lev: Decimal,
           first: Decimal, total: Decimal, entry_qty: Decimal, now: float) -> tuple[Decimal | None, str]:
    """(추가 증거금, 이유) — None 이면 확장 안 함. 순수 함수."""
    if ext.get("state") != "wait":
        return None, "이미 시도함"
    if side != "SHORT" or status != "STAGE1_OPEN" or stage != 1:
        return None, "첫 익절 전 1단계 SHORT 아님"
    if int(ext.get("tries") or 0) >= MAX_TRIES and now - float(ext.get("at") or 0) < REST_SEC:
        return None, "거절이 이어져 쉬는 중"
    lo, hi, part = _d(ext.get("roi")), _d(ext.get("max_roi")), _d(ext.get("part"))
    if not (0 < lo <= hi and 0 < part <= 1) or not -hi <= roi <= -lo:
        return None, "구간 밖"
    if first <= 0 or entry_qty <= 0 or abs(qty / entry_qty - 1) > SAME_TOL or abs(total / first - 1) > SAME_TOL or abs(qty * avg / lev / first - 1) > FILL_TOL:
        return None, "첫 진입 그대로가 아님(사람이 손댐)"
    return (first * part).quantize(Decimal("0.01")), ""


def _save(db, si, ext: dict) -> None:
    si.entry_signal_meta = {**(si.entry_signal_meta or {}), "ext": ext}       # 새 dict 로 — JSONB 변경 감지 · 부모·자식이 같은 객체를 나눠 쓰지 않게
    db.commit()


def _position(execs, si) -> tuple[Decimal, Decimal, Decimal] | None:
    """거래소의 (수량, 평단, 강제청산가) — 조회 실패 None."""
    try:
        rows = execs.client.get_position_risk(symbol=si.symbol)
        for x in [rows] if isinstance(rows, dict) else rows:
            if x.get("symbol") == si.symbol and x.get("positionSide") == si.side:
                return abs(_d(x.get("positionAmt"))), _d(x.get("entryPrice")), _d(x.get("liquidationPrice"))
        return Decimal("0"), Decimal("0"), Decimal("0")
    except Exception as e:  # noqa: BLE001
        logger.warning("[%s] #%s 포지션 조회 실패: %s", FIX, si.id, type(e).__name__)
        return None


def _rejected(e: BaseException) -> bool:
    """주문이 나가지 않았음이 확실한 실패인가(= 나중에 다시 해도 두 번 사지 않는다)."""
    from app.integrations.binance.client import BinanceAPIError
    from app.services.execution_service import PreflightCheckFailed
    if isinstance(e, BinanceAPIError):
        return bool(e.locally_suppressed) or (isinstance(e.code, int) and e.code not in UNKNOWN_CODES and (e.status_code or 400) < 500)
    return isinstance(e, (PreflightCheckFailed, ValueError))


def _tell(db, si, kind: str, title: str, body: str, payload: dict) -> None:
    from app.models.risk_event import RiskEvent
    try:
        db.add(RiskEvent(strategy_instance_id=si.id, event_type=kind, severity="INFO" if kind == "PUMP_EXTENDED" else "WARN",
                         title=title, message=body, event_payload=payload))
        db.commit()
        from app.services.notification_service import NotificationService
        NotificationService(db).send_system_alert(title=title, body=body)
        db.commit()
    except Exception as e:  # noqa: BLE001 — 알림 실패가 매매를 막지 않게
        db.rollback()
        logger.warning("[%s] #%s 알림 실패: %s", FIX, si.id, type(e).__name__)


def _settle(db, si, execs, ext: dict, now: float) -> bool:
    """「보냄」 상태를 거래소 포지션으로 확정한다. True = 이번 회차 손절·익절 판정을 건너뛴다."""
    pos, was, want = _position(execs, si), _d(ext.get("qty0")), _d(ext.get("add_qty"))
    if pos is not None and pos[0] >= was + want / 2 and pos[1] > 0:           # 늘었다 = 체결
        si.current_position_qty = -pos[0]
        si.avg_entry_price = pos[1]                                         # 손절·익절은 새 평단 기준 — 스트림을 기다리지 않고 바로 맞춘다
        if pos[2] > 0:
            si.liquidation_price = pos[2]
        _save(db, si, {**ext, "state": "done", "avg1": float(pos[1])})
        logger.warning("[%s] 📐 #%s %s 포지션 확장 +%s USDT → 평단 %s", FIX, si.id, si.symbol, ext.get("usdt"), pos[1])
        _tell(db, si, "PUMP_EXTENDED", f"📐 포지션 확장 — #{si.id} {si.symbol} SHORT",
              f"손실 {ext['roi']:g}% 에서 증거금 {ext.get('usdt')} USDT 만큼 포지션을 늘렸습니다(한 번만).\n"
              f"평단 {ext.get('avg0')} → {float(pos[1]):.8g} · 손절 = 합친 증거금의 {_d(si.force_sl_roi_override):g}%", dict(ext))
        return True
    if now - float(ext.get("at") or 0) < SETTLE_SEC:
        return True
    _save(db, si, {**ext, "state": "unknown"})
    _tell(db, si, "PUMP_EXTEND_UNKNOWN", f"⚠️ 포지션 확장 결과 확인 필요 — #{si.id} {si.symbol}",
          "확장 주문을 냈는데 포지션이 늘었는지 확인하지 못했습니다. 다시 넣지 않습니다. 손절은 계속 작동합니다 — 바이낸스에서 수량을 확인해 주세요.", dict(ext))
    return False


def maybe_extend(db, si, execs, risk, *, now: float | None = None) -> bool:
    """손절 판정 바로 앞에서 부른다. True = 이번 회차의 손절·익절 판정을 건너뛴다(방금 확장했거나 결과를 확인하는 중). 예외를 밖으로 던지지 않는다."""
    if str(getattr(si, "entry_signal", "") or "") not in SIGNALS:
        return False
    ext = (getattr(si, "entry_signal_meta", None) or {}).get("ext")
    if not isinstance(ext, dict) or ext.get("state") not in ("wait", "sent"):
        return False
    now = datetime.now(timezone.utc).timestamp() if now is None else now
    try:
        if ext["state"] == "sent":
            return _settle(db, si, execs, ext, now)
        return _try(db, si, execs, risk, ext, now)
    except Exception as e:  # noqa: BLE001 — 확장이 손절을 막지 않는다
        logger.error("[%s] #%s 확장 판정 오류 → 손절 판정 계속: %s", FIX, getattr(si, "id", "?"), type(e).__name__, exc_info=True)
        db.rollback()
        return False


def _try(db, si, execs, risk, ext: dict, now: float) -> bool:
    from app.services.mark_price_cache import get_mark_price
    from app.services.pump_flip_live import fam_by_origin, live_params
    avg, qty, lev, mark = _d(si.avg_entry_price), abs(_d(si.current_position_qty)), _d(si.leverage) or Decimal("1"), _d(get_mark_price(si.symbol))
    if mark <= 0:                                       # 실시간 값이 없으면 손절 판정과 같은 예비값
        snap = risk.position_repo.latest_by_strategy(si.id)
        mark = _d(getattr(snap, "mark_price", None))
    if avg <= 0 or mark <= 0 or qty <= 0:
        return False
    roi = roi_of(si.side, avg, mark, lev)
    if roi > -_d(ext.get("roi")):
        return False                                                        # 대부분의 회차는 여기서 끝난다(주문 기록 조회 없이)
    qty0 = entry_qty(db, si)
    usdt, why = decide(ext, side=si.side, status=str(si.status or ""), stage=int(si.current_stage or 0), roi=roi, qty=qty, avg=avg, lev=lev,
                       first=first_capital(si), total=_d(si.total_capital), entry_qty=qty0, now=now)
    if usdt is None:
        if why.startswith("첫 진입"):
            logger.info("[%s] #%s %s 확장 안 함 — %s (수량 %s · 진입 주문 %s)", FIX, si.id, si.symbol, why, qty, qty0)
        return False
    fam = fam_by_origin(si.entry_origin)
    if fam is None or fam.signal != si.entry_signal or not live_params(db, fam)["ok"]:
        return False                                                        # 사장님이 이 가족을 끄면 새 돈은 들어가지 않는다 — 손절만 남는다
    if risk._added_margin_recorded(si.id) > 0 or risk._liq_guard(si, si.side, avg, mark):
        return False                                                        # 사람이 관리 중 · 강제청산 코앞
    from app.integrations.binance.client import get_ip_ban_remaining_sec
    if get_ip_ban_remaining_sec() > 0:
        return False
    before = _position(execs, si)
    if before is None or abs(before[0] / qty - 1) > SAME_TOL:
        return False                                                        # 거래소와 기록이 다르면 건드리지 않는다
    add_qty = usdt * lev / mark
    sent = {**ext, "state": "sent", "at": now, "usdt": float(usdt), "qty0": str(before[0]), "add_qty": str(add_qty), "avg0": float(avg), "roi_at": round(float(roi), 2)}
    _save(db, si, sent)                                                     # E1: 주문 전에 저장 — 여기서 죽어도 다시 보내지 않는다
    from app.services.execution_service import EXTEND_ORIGIN
    err: BaseException | None = None
    try:
        execs.add_position_now(si.id, amount_usdt=usdt, order_type="MARKET", mode="preserve", origin=EXTEND_ORIGIN)
    except Exception as e:  # noqa: BLE001
        err = e
        db.rollback()
        db.refresh(si)
        logger.warning("[%s] #%s %s 확장 주문 실패: %s %s", FIX, si.id, si.symbol, type(e).__name__, str(e)[:120] if isinstance(e, ValueError) else getattr(e, "code", ""))
    if err is not None and _rejected(err):
        after = _position(execs, si)
        if after is not None and after[0] < before[0] + add_qty / 2:        # 정말 안 늘었다 → 다음에 다시
            n = int(ext.get("tries") or 0) % MAX_TRIES + 1
            _save(db, si, {**ext, "state": "wait", "tries": n, "at": now})
            if n == 1:
                _tell(db, si, "PUMP_EXTEND_FAILED", f"⚠️ 포지션 확장 실패 — #{si.id} {si.symbol}",
                      f"손실 {float(-roi):.1f}% 에서 {usdt} USDT 를 더 넣지 못했습니다({type(err).__name__}"
                      f"{' ' + str(err.code) if getattr(err, 'code', None) else ''}). 손절은 그대로 작동하고, 구간 안이면 다시 시도합니다.", {**ext, "error": type(err).__name__})
            return False
    return _settle(db, si, execs, sent, now)
