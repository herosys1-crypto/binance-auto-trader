"""급등 정점 SHORT · 돌파 LONG — 실주문 경로 (Fix 501 · 2026-12-02 사장님 「12/15 판정 결과에 따른 개발을 지금 개발해둬」).

켜는 법(사장님만): `pumpflip_mode = on` + `pumpflip_margin_usdt`(진입 증거금) + `pumpflip_loss_breaker_usdt`(가족 손실 한도) 를 넣고
자동매매 전면 중단(auto_trading_halt)을 푼다. 셋 중 하나라도 없으면 실주문은 나가지 않고 그림자 기록만 한다(fail-closed).

진입: 그림자 판정(services/pump_flip.py)이 낸 「open」 사건 그대로 — 그 4H 봉 마감 직후 시장가 1단계.
  · 템플릿 1단계 · 레버리지 2배 고정 · 증거금 = pumpflip_margin_usdt
  · 손절 = 엔진 강제 손절(force_sl_roi_override = 손절 가격폭 × 2) — 실시간(15초) · 판정 사건의 손절가와 같다
  · 익절 = 엔진 TP1 전량(tp1_qty_ratio 100 · TP1~20 모두 명시 → v127 「옛 100% 잔재」 안전망이 25% 로 바꾸지 않음)
           tp1 % = 익절 가격폭 × 2 (SHORT −12.5% → 25 · LONG +25% → 50)
  · 기한 = 진입 뒤 10일 → 이 모듈이 전량 시장가 정리(expire_once)
생성 관문은 공용 create_strategy_instance 가 그대로 건다: 자동매매 중단 · 가족 하루 최대(daily_max_pumpflip) ·
  차트 자리 게이트(이 가족 기본 off — 급등 종목은 정의상 그 게이트의 반대) · 손실 차단기 · 계정 동시 한도 · 킬스위치는 주문 단계.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Callable

logger = logging.getLogger(__name__)
FIX = "Fix501"
SIGNAL = "pumpflip"
ENTRY_ORIGIN = "auto_pumpflip"
STYPE = "pump_flip"
LEVERAGE = 2
S_MODE, S_MARGIN, S_MAXC, S_LOSS = "pumpflip_mode", "pumpflip_margin_usdt", "pumpflip_max_concurrent", "pumpflip_loss_breaker_usdt"
MAXC_DEFAULT = 2            # Claude가 정함 — 동시 2개면 최악 동시 손실 ≈ 증거금 × 1.0
MARGIN_MAX = 5000.0         # 오타 방지 상한 (사장님 숫자가 이보다 크면 거절)
HOLD = timedelta(days=10)
MAX_DRIFT_PCT = 3.0         # Claude가 정함 — 주문 직전 가격이 판정 종가에서 이만큼 넘게 움직였으면 쫓지 않는다(손익 기준 유지)

# 관제실 칸 (auto_control 이 이 표를 그대로 읽는다) — 값 · 설명 · 출처
SETTINGS: dict[str, tuple[str, str, str]] = {
    S_MODE: ("shadow", "off | shadow(가상 기록만) | on(실주문 — 아래 증거금·손실 한도가 0 이면 안 나감 · 자동매매 전면 중단이면 안 나감)",
             "사장님 12/01 「가상매매를 진행」 · 실주문 켜기는 사장님"),
    S_MARGIN: ("0", "진입 1번 증거금 USDT (레버리지 2배 고정). 0 = 실주문 안 함", "사장님이 정함 — 아직 0"),
    S_LOSS: ("0", "이 가족 최근 7일 실현 손실 한도 USDT (손실 차단기). 0 = 실주문 안 함", "사장님이 정함 — 아직 0"),
    S_MAXC: (str(MAXC_DEFAULT), "동시에 들고 있는 실주문 종목 수 상한", "Claude가 정함"),
}


def _s(db, key: str) -> str | None:
    from app.services.system_settings_service import SystemSettingsService
    v = SystemSettingsService(db).get(key)
    return None if v is None else str(v).strip()


def _pos_num(raw: str | None, hi: float) -> float | None:
    try:
        v = float(raw) if raw not in (None, "") else None
    except (TypeError, ValueError):
        return None
    return v if v is not None and v == v and 0 < v <= hi else None


def live_params(db) -> dict:
    """실주문 준비 상태. ok=False 면 이유를 담는다 — 그림자 기록은 따로 계속된다."""
    mode = (_s(db, S_MODE) or "shadow").lower()
    margin = _pos_num(_s(db, S_MARGIN), MARGIN_MAX)
    loss = _pos_num(_s(db, S_LOSS), 100000.0)
    maxc_raw = _pos_num(_s(db, S_MAXC), 20)
    p = {"mode": mode, "margin": margin, "loss_limit": loss, "max_concurrent": int(maxc_raw) if maxc_raw else MAXC_DEFAULT}
    why = []
    if mode != "on":
        why.append("모드 on 아님")
    if margin is None:
        why.append(f"{S_MARGIN} 없음")
    if loss is None:
        why.append(f"{S_LOSS} 없음")
    p["ok"], p["why"] = not why, " · ".join(why)
    return p


def order_numbers(ev: dict) -> dict:
    """판정 사건 → 엔진 숫자 (순수 함수). 손절·익절 ROI% = 가격폭% × 레버리지."""
    e, sl, tp = float(ev["price"]), float(ev["sl"]), float(ev["tp"])
    if not (e > 0 and sl > 0 and tp > 0):
        raise ValueError("가격이 0 이하")
    side = ev["side"]
    if side == "SHORT":
        sl_pct, tp_pct = (sl / e - 1) * 100, (1 - tp / e) * 100
    elif side == "LONG":
        sl_pct, tp_pct = (1 - sl / e) * 100, (tp / e - 1) * 100
    else:
        raise ValueError(f"방향 {side}")
    if not (0 < sl_pct < 50 and 0 < tp_pct < 50):
        raise ValueError(f"손절 {sl_pct:.2f}% · 익절 {tp_pct:.2f}% 범위 밖")
    return {"side": side, "sl_roi": round(sl_pct * LEVERAGE, 4), "tp_roi": round(tp_pct * LEVERAGE, 4)}


def template_kwargs(symbol: str, side: str, margin: float, tp_roi: float, now: datetime) -> dict:
    """1단계 · TP1 전량. TP2~20 도 값을 채워야 v127 안전망이 TP1 100% 를 25% 로 바꾸지 않는다(tp_sl_orchestrator)."""
    D = lambda v: Decimal(str(v))      # noqa: E731
    kw: dict[str, Any] = {
        "name": f"PUMPFLIP_{symbol}_{side}_{now:%Y%m%d_%H%M%S_%f}", "strategy_type": STYPE, "side": side,
        "leverage": LEVERAGE, "total_capital": D(margin),
        "stages_config": {"capitals": [float(margin)], "trigger_percents": [None], "stages_count": 1},
        "stage1_capital": D(margin), "stop_loss_percent_of_capital": D(90), "is_active": True,
    }
    for n in range(1, 21):
        kw[f"tp{n}_percent"] = D(round(tp_roi + (n - 1) * 0.01, 4))
        kw[f"tp{n}_qty_ratio"] = D(100 if n == 1 else 0)
    return kw


def _mainnet_account_id(db) -> int | None:
    from sqlalchemy import select
    from app.models.exchange_account import ExchangeAccount
    return db.execute(select(ExchangeAccount.id).where(ExchangeAccount.is_testnet.is_(False))).scalars().first()


def _active(db) -> list:
    from sqlalchemy import select
    from app.core.strategy_status import ACTIVE_LIKE
    from app.models.strategy_instance import StrategyInstance as SI
    return db.execute(select(SI).where(SI.entry_signal == SIGNAL, SI.status.in_(tuple(ACTIVE_LIKE)))).scalars().all()


def _tag(db, si, tags: dict) -> bool:
    for attempt in (1, 2):
        try:
            if attempt == 2:
                db.rollback()
                db.refresh(si)
            for k, v in tags.items():
                setattr(si, k, v)
            db.commit()
            return True
        except Exception as e:  # noqa: BLE001
            logger.error("[%s] #%s 표식 저장 실패(%d번째): %s", FIX, getattr(si, "id", "?"), attempt, e)
    try:
        db.rollback()
    except Exception:  # noqa: BLE001
        pass
    return False


def _stop_untagged(db, si) -> None:
    """표식 없는 인스턴스가 기본 손절·익절(−25% · TP 사다리)로 돌지 않게 1단계 전에 멈춘다."""
    try:
        db.rollback()
        db.refresh(si)
        if not si.current_position_qty:
            si.status = "STOPPED"
            si.last_error_message = f"[{FIX}] 표식 저장 실패 — 1단계 전에 멈춤"
            db.commit()
            logger.critical("[%s] #%s 표식 실패 → 멈춤", FIX, si.id)
        else:
            logger.critical("[%s] #%s 표식 실패 · ⚠️ 포지션 있음 — 사람 확인 필요", FIX, si.id)
    except Exception as e:  # noqa: BLE001
        logger.critical("[%s] #%s 표식 실패 뒤 멈춤도 실패 — 사람 확인 필요: %s", FIX, getattr(si, "id", "?"), e)


def open_live(db, symbol: str, ev: dict, p: dict, *, svc_factory: Callable[[Any], Any] | None = None,
              active_fn: Callable[[Any], list] | None = None, now: datetime | None = None,
              price_now: float | None = None) -> tuple[bool, str]:
    """그림자 「open」 사건 하나를 실주문 인스턴스로. 반환 (만들었나, 이유). 예외를 밖으로 던지지 않는다.
    price_now = 주문 직전 현재가(없으면 진입 안 함) — 판정 종가에서 MAX_DRIFT_PCT 넘게 움직였으면 쫓지 않는다(교차 감사)."""
    if not p.get("ok"):
        return False, p.get("why") or "준비 안 됨"
    now = now or datetime.now(timezone.utc)
    try:
        nums = order_numbers(ev)
    except (KeyError, TypeError, ValueError) as e:
        return False, f"숫자 오류: {e}"
    try:
        drift = abs(float(price_now) / float(ev["price"]) - 1) * 100
    except (TypeError, ValueError, ZeroDivisionError):
        return False, "현재가 없음"
    if not drift == drift or drift > MAX_DRIFT_PCT:
        return False, f"가격이 판정 종가에서 {drift:.1f}% 움직임 — 쫓지 않음"
    active = (active_fn or _active)(db)
    if any(str(getattr(si, "symbol", "")) == symbol for si in active):
        return False, "이미 보유"
    if len(active) >= int(p["max_concurrent"]):
        return False, f"동시 상한 {len(active)}/{p['max_concurrent']}"
    if svc_factory is None:
        from app.services.strategy_service import StrategyService
        svc_factory = StrategyService
    from app.models.strategy_template import StrategyTemplate
    try:
        tpl = StrategyTemplate(**template_kwargs(symbol, nums["side"], p["margin"], nums["tp_roi"], now))
        db.add(tpl)
        db.flush()
        acc_id = _mainnet_account_id(db)
        if acc_id is None:
            db.rollback()
            return False, "실계정 없음"
        si = svc_factory(db).create_strategy_instance(
            user_id=1, exchange_account_id=acc_id, strategy_template_id=tpl.id, symbol=symbol, side=nums["side"],
            start_price=Decimal(str(ev["price"])), leverage_override=LEVERAGE, entry_origin=ENTRY_ORIGIN)
    except ValueError as e:
        db.rollback()
        from app.services.auto_family_registry import is_limit_error
        return False, ("생성 관문: " if is_limit_error(e) else "생성 거절: ") + str(e)[:160]
    except Exception as e:  # noqa: BLE001
        db.rollback()
        return False, f"생성 오류: {e}"
    tags = {"force_sl_enabled_override": True, "force_sl_roi_override": Decimal(str(nums["sl_roi"])),
            "tp1_pct_override": Decimal(str(nums["tp_roi"])), "entry_signal": SIGNAL,
            "entry_signal_meta": {"fix": FIX, "side": nums["side"], "entry_ref": float(ev["price"]), "sl": float(ev["sl"]),
                                  "tp": float(ev["tp"]), "sig_t": ev.get("sig_t"), "entry_t": ev.get("t"),
                                  "hold_until": (now + HOLD).isoformat()}}
    if not _tag(db, si, tags):
        _stop_untagged(db, si)
        return False, "표식 실패 → 멈춤"
    logger.warning("[%s] 🧪→💰 실주문 #%s %s %s 증거금 %s · 손절 ROI %s · 익절 ROI %s", FIX, si.id, symbol, nums["side"],
                   p["margin"], nums["sl_roi"], nums["tp_roi"])
    return True, f"#{si.id}"


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def expired(meta: dict | None, now: datetime, started: datetime | None = None) -> bool:
    """10일 기한. hold_until 이 없거나 깨졌으면 시작 시각 + 10일로 본다(영구 제외 방지 — 교차 감사)."""
    try:
        return _aware(now) >= _aware(datetime.fromisoformat(str((meta or {})["hold_until"])))
    except (KeyError, TypeError, ValueError):
        if started is None:
            logger.warning("[%s] 기한 정보도 시작 시각도 없음 — 정리 판단 불가", FIX)
            return False
        return _aware(now) >= _aware(started) + HOLD


def expire_once(db, *, now: datetime | None = None, close_fn: Callable[[Any, Any], None] | None = None,
                active_fn: Callable[[Any], list] | None = None) -> int:
    """10일 지난 실주문 포지션을 전량 시장가 정리. 모드와 관계없이 돈다(켰다 끈 뒤에도 남은 포지션을 정리)."""
    now = now or datetime.now(timezone.utc)
    n = 0
    for si in (active_fn or _active)(db):
        if not si.current_position_qty or not expired(si.entry_signal_meta, now,
                                                         getattr(si, "started_at", None) or getattr(si, "created_at", None)):
            continue
        try:
            (close_fn or _close)(db, si)
            n += 1
            logger.warning("[%s] ⏰ #%s %s 10일 기한 정리", FIX, si.id, si.symbol)
        except Exception as e:  # noqa: BLE001
            db.rollback()
            from app.services.execution_service import is_no_position_error
            if is_no_position_error(e):
                continue
            logger.warning("[%s] #%s 기한 정리 실패: %s", FIX, si.id, e)
    return n


def _close(db, si) -> None:
    from app.core.crypto import decrypt_text
    from app.models.exchange_account import ExchangeAccount
    from app.services.execution_service import ExecutionService
    acc = db.get(ExchangeAccount, si.exchange_account_id)
    if acc is None or acc.is_testnet:
        raise RuntimeError("실계정 아님 — 정리하지 않음")
    ExecutionService(db, api_key=decrypt_text(acc.api_key_enc), api_secret=decrypt_text(acc.api_secret_enc),
                     is_testnet=False).emergency_close_position(si.id, quantity=Decimal(str(si.current_position_qty)).copy_abs())
