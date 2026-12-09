"""⛔ [폐지] 자동 증거금 추가 워커 — Fix 340 (2026-09-04 사장님 지시).

🚨 **이 워커는 더 이상 실행되지 않는다.** 스케줄러 등록이 제거됐고,
   `run_auto_add_margin()` 은 진입 즉시 반환한다.

사장님: "증거금 주입은 필요없는 기능이야. 지금 포지션 진입후 손실이면
        10usdt 남기고 부분손절입니다. 그런데 왜 증거금 주입이 필요한가
        이기능은 삭제해줘"

부분손절 사양(Fix 304~326)과 정면 충돌한다 — 손실 포지션에 300 을 더 넣어
버티는 것은 「10 USDT 남기고 잘라내고 다음 단계」와 반대다.
수동 증거금 추가(`POST /strategies/{id}/add-margin`)는 그대로 살아 있다.

────────────────────────── 아래는 폐지 전 원문 ──────────────────────────

🎯 v220 (2026-08-22 사장님!): 자동 증거금 추가 워커!

사장님 verbatim (2026-08-22):
"자동 증거금 추가 = 이건 2단계 진입후 손실이 추가로 발생해서 전체손실이 30% 넘어가면
 초기금액으로 증거금을 추가해줘 3단계 진입전에 청산가를 높이고
 심볼차트가 하락이 시작하면 3단계 진입을 해줘
 최종청산가는 -80% 손실일때 청산하는걸로 해줘"

로직:
1. 매 15초 실행!
2. 활성 심볼 스캔:
   - current_stage >= 2 (2단계 진입 완료!)
   - 자동 진입 소스만 (auto_bb_break% / sajangnim_top% 등!)
   - 심볼:side 24h dedup!
3. ROI 계산 (unrealized_pnl / margin!):
   - ROI < -30% 감지!
4. 액션:
   - ExecutionService.add_position_margin(strategy_id, amount=300) 자동 호출!
   - Redis add_margin_done:{symbol}:{side} = TTL 24h!
   - 텔레그램 알림!

효과:
- 청산가 상승 = 유지!
- 3단계 진입 조건 대기 (stage_trigger가 감지!)
- 최종 -80% ROI = evaluate_stop_loss 자동 청산 (사장님 완성!)

안전:
- ISOLATED 모드만 (CROSS = 실패!)
- 여유 잔액 부족 = 실패 로그!
- 심볼:side 24h dedup = 중복 방지!
- MAX 1건/사이클 (남발 방지!)
"""
from __future__ import annotations

import logging
from decimal import Decimal
from datetime import datetime, timezone

from sqlalchemy import select

from app.core.database import SessionLocal
from app.core.strategy_status import ACTIVE_LIKE
from app.models.exchange_account import ExchangeAccount
from app.models.strategy_instance import StrategyInstance
from app.models.strategy_template import StrategyTemplate
from app.models.system_setting import SystemSetting

logger = logging.getLogger(__name__)

# 🚨 Fix 238 (2026-08-31 사장님 선택 「B」): 옛 코드는 여기에
#   DEFAULT_ADD_MARGIN_USDT = 300 이 있었고, 모든 전략에 **일괄 300** 을 넣었다.
#
#   사장님 verbatim (2026-08-22 v220):
#     "전체손실이 30% 넘어가면 **초기금액으로** 증거금을 추가해줘"
#
#   당시 초기금액은 300 이었다(v219 마틴게일 300/600/1800) — 값이 맞았다.
#   그런데 2026-08-26 Fix 133 이 사다리를 10/300/600 으로 바꿔 초기금액이
#   10 이 된 뒤에도 이 300 만 **따라가지 않고 얼어붙었다** = 사장님 문장과 30배 차이.
#
#   → 이제 「초기금액」을 **그 전략 자신의 1단계 자본**으로 읽는다.
#     10 으로 시작한 전략은 10, 500 으로 시작한 전략은 500 을 받는다.
#     전역 상수는 없다 — 모르면 넣지 않는다(fail-closed).
#
#   ⚠️ SystemSetting `auto_add_margin_usdt` 에 양수를 넣으면 그 값으로 **고정**된다
#     (옛 동작으로 되돌리려면 300 을 넣으면 된다). 0 은 여전히 기능 OFF.
ROI_TRIGGER = -30.0  # 사장님 verbatim: 전체 손실 30%!
DEDUP_TTL_SEC = 86400  # 24h dedup!

# 자동 진입 소스만 (사장님 사상 = 자동만!)
AUTO_ENTRY_TYPES = (
    "auto_bb_break",
    "sajangnim_top",
    "realtime_reentry",
    "chart_pattern",
)


def _resolve_add_margin_mode(db) -> tuple[str, Decimal | None]:
    """투입 금액 결정 방식.

    Returns:
        ("off", None)          — 명시적 0 = 기능 OFF
        ("fixed", Decimal)     — 사장님이 설정에 넣은 고정 금액
        ("per_strategy", None) — 미설정 = **그 전략의 1단계 자본** (Fix 238, 사장님 선택 B)


    🚨 Fix 165 (2026-08-26): 헌법 83 (0 = OFF 는 0 을 반환해야 한다) **세 번째 재발**.

    옛 코드:
        if val > 0:
            return val
        ...
        return <전역 300 상수>            # ← 0 을 넣으면 여기로 떨어져 300 이 됐다

    즉 `auto_add_margin_usdt = 0` 은 「끄기」가 아니라 「300」이었다.
    이 워커엔 별도 ON/OFF 스위치도 없어서 **끌 방법이 존재하지 않았다.**
    Fix 108 (`sajangnim_top_short_daily_limit`) 과 완전히 같은 패턴.

    미설정(row 없음)은 기존 동작(300)을 그대로 유지한다 — 사장님이 요구하지 않은
    동작 변경을 끼워넣지 않기 위해서다. 끄려면 명시적으로 0 을 넣으면 된다.
    """
    try:
        row = db.get(SystemSetting, "auto_add_margin_usdt")
        if row is not None and row.value is not None and str(row.value).strip() != "":
            val = Decimal(str(row.value).strip())
            if val <= 0:
                return ("off", None)          # 명시적 0 = OFF
            return ("fixed", val)
    except Exception as e:
        logger.warning(
            "[auto_add_margin] auto_add_margin_usdt 파싱 실패 → 전략별 1단계 자본 사용: %s", e,
        )
    return ("per_strategy", None)     # Fix 238: 미설정 = 사장님 「초기금액으로」


def _stage1_capital_of(db, si) -> Decimal | None:
    """그 전략의 **1단계 자본** = 사장님이 말한 「초기금액」 (Fix 238).

    조회 순서 — 전부 **사장님이 정한 값**이다:
      1. StrategyStagePlan(stage_no=1).planned_capital  ← 실제로 깔린 계획
      2. template.stages_config["capitals"][0]          ← 화면 입력값
      3. template.stage1_capital                        ← 구 컬럼

    셋 다 없으면 **None** — 금액을 지어내지 않는다 (Fix 237 과 같은 원칙).
    """
    try:
        from app.models.strategy_stage_plan import StrategyStagePlan as _SP
        plan = (
            db.query(_SP)
            .filter(_SP.strategy_instance_id == si.id, _SP.stage_no == 1)
            .one_or_none()
        )
        if plan is not None and plan.planned_capital:
            v = Decimal(str(plan.planned_capital))
            if v > 0:
                return v
        tpl = db.get(StrategyTemplate, si.strategy_template_id) if si.strategy_template_id else None
        if tpl is not None:
            cfg = tpl.stages_config if isinstance(tpl.stages_config, dict) else {}
            caps = cfg.get("capitals") or []
            if caps and caps[0]:
                v = Decimal(str(caps[0]))
                if v > 0:
                    return v
            if getattr(tpl, "stage1_capital", None):
                v = Decimal(str(tpl.stage1_capital))
                if v > 0:
                    return v
    except Exception:
        logger.exception("[Fix238] #%s 1단계 자본 조회 실패", getattr(si, "id", "?"))
    return None


def _redis():
    from app.core.redis_client import get_redis_client
    return get_redis_client()


def _already_done(symbol: str, side: str) -> bool:
    """심볼:side 24h dedup 확인!"""
    try:
        v = _redis().get(f"add_margin_done:{symbol}:{side}")
        return v is not None
    except Exception:
        return False


def _mark_done(symbol: str, side: str) -> None:
    """dedup 마크!"""
    try:
        _redis().setex(
            f"add_margin_done:{symbol}:{side}",
            DEDUP_TTL_SEC, "1",
        )
    except Exception:
        pass


def _calc_roi_pct(si: StrategyInstance) -> float | None:
    """ROI % 계산 (unrealized_pnl / margin × 100)"""
    try:
        pnl = float(si.unrealized_pnl or 0)
        margin = float(si.total_capital or 0)
        if margin <= 0:
            return None
        return (pnl / margin) * 100.0
    except Exception:
        return None


def run_auto_add_margin() -> dict:
    # ⛔ Fix 340: 폐지된 기능. 어떤 경로로 불려도 아무것도 하지 않는다.
    #   (스케줄러 등록은 제거됐지만, 남은 호출처가 있어도 발주되지 않게 막는다.)
    logger.info("[Fix340] auto_add_margin 은 폐지된 기능입니다 — 아무것도 하지 않습니다 "
                "(사장님 2026-09-04: 부분손절 사양과 충돌). 수동 증거금 추가는 그대로 동작합니다.")
    return

    """매 15초 = 자동 증거금 추가 감지!"""
    db = SessionLocal()
    added = 0
    skipped = 0
    results: list[dict] = []
    try:
        # 1. mainnet 계정
        from app.services.primary_account import primary_account  # Fix 529 주 계정 (실계정 여러 개여도 멈추지 않게)
        account = primary_account(db)
        if not account:
            return {"note": "mainnet 계정 없음!", "added": 0}

        # ═══════════════════════════════════════════════════════════════
        # 🚨 Fix 164 (2026-08-26): Kill-Switch 가 이 워커를 막지 못하고 있었다.
        #
        # 시스템 전체에서 AccountKillSwitchService.is_enabled 를 검사하는 지점은
        # 5곳뿐이고 (execution_service.py:192/239/1143/1262, strategy_service.py:222)
        # add_position_margin (execution_service.py:883) 은 그 안에 없다.
        # → KS 가 켜진 「비상 정지」 상태에서도 -30% 포지션에 300 USDT 가 계속 들어갔다.
        #   KS 안내문의 "신규 주문 자동 차단" 이 사실이 아니었다.
        #
        # ⚠️ 검사를 add_position_margin **안**에 넣지 않은 이유:
        #    그 메서드는 운영자의 수동 증거금 추가와 공유된다. KS 중에 수동 증거금
        #    투입까지 막으면 청산 직전 포지션을 구할 수단을 빼앗아 **오히려 손실을
        #    만들 수 있다**. 막아야 할 것은 「자동」 투입이므로 워커 쪽에 둔다.
        # ═══════════════════════════════════════════════════════════════
        try:
            from app.services.account_kill_switch_service import AccountKillSwitchService
            if AccountKillSwitchService(db).is_enabled(account.id):
                logger.warning(
                    "[auto_add_margin] ⛔ Fix164: 계정 #%s Kill-Switch 활성 = 자동 증거금 추가 정지 "
                    "(수동 추가는 계속 가능)", account.id,
                )
                return {"note": "kill-switch 활성 = 자동 증거금 추가 정지", "added": 0, "skipped": 0}
        except Exception as _ks_e:
            # 확인 실패 = 투입 보류 (fail-SAFE — 자본을 넣는 방향이므로 보수적으로)
            logger.error("[auto_add_margin] ⛔ Kill-Switch 확인 실패 → 투입 보류: %s", _ks_e)
            return {"note": f"kill-switch 확인 실패 = 보류 ({_ks_e})", "added": 0, "skipped": 0}

        # 2. 증거금 금액 방식 (0 = OFF)
        _mode, _fixed_amount = _resolve_add_margin_mode(db)
        if _mode == "off":
            logger.info("[auto_add_margin] ⏹️ Fix165: auto_add_margin_usdt=0 = 기능 OFF")
            return {"note": "auto_add_margin_usdt=0 = OFF", "added": 0, "skipped": 0}
        logger.info(
            "[auto_add_margin] 금액 방식 = %s",
            "고정 %s USDT" % _fixed_amount if _mode == "fixed"
            else "Fix238 = 전략별 1단계 자본 (사장님 「초기금액으로」)",
        )

        # 3. 활성 심볼 스캔
        rows = db.execute(
            select(StrategyInstance, StrategyTemplate)
            .join(StrategyTemplate, StrategyInstance.strategy_template_id == StrategyTemplate.id)
            .where(StrategyInstance.status.in_(list(ACTIVE_LIKE)))
            .where(StrategyInstance.is_archived.is_(False))   # Fix 158
            .where(StrategyInstance.copy_parent_id.is_(None))   # 👥 3b: 주 계정 키로 증거금 — 복제 자식 제외
            .where(StrategyInstance.current_stage >= 2)  # 2단계 이상!
        ).all()

        if not rows:
            return {"note": "2단계 이상 활성 없음!", "added": 0}

        # 4. ExecutionService 준비
        from app.services.execution_service import ExecutionService
        from app.core.crypto import decrypt_text
        _exec = ExecutionService(
            db,
            api_key=decrypt_text(account.api_key_enc),
            api_secret=decrypt_text(account.api_secret_enc),
            is_testnet=account.is_testnet,
        )

        # 5. 대상 심볼 처리
        for si, tpl in rows:
            if added >= 1:  # MAX 1건/사이클 (남발 방지!)
                break

            # 자동 진입 소스만!
            stype = tpl.strategy_type or ""
            if not any(stype.startswith(t) for t in AUTO_ENTRY_TYPES):
                skipped += 1
                continue

            # 24h dedup 확인!
            if _already_done(si.symbol, si.side):
                skipped += 1
                continue

            # ROI 계산!
            roi = _calc_roi_pct(si)
            if roi is None:
                skipped += 1
                continue

            # ROI < -30% 감지!
            if roi > ROI_TRIGGER:  # -30보다 크면 (-20, -10 등!) skip
                skipped += 1
                continue

            # 🚨 Fix 238 (사장님 선택 B): 「초기금액」 = **그 전략의 1단계 자본**.
            if _mode == "fixed":
                add_amount = _fixed_amount
            else:
                add_amount = _stage1_capital_of(db, si)
                if add_amount is None or add_amount <= 0:
                    skipped += 1
                    logger.warning(
                        "[Fix238] #%s %s 1단계 자본 불명 = 증거금 추가 skip "
                        "(금액을 지어내지 않는다)", si.id, si.symbol,
                    )
                    continue

            # 실 증거금 추가!
            try:
                logger.warning(
                    "[auto_add_margin] 🚨 v220 트리거! %s %s stage=%d ROI=%.2f%% (<%.0f%%) → 증거금 +%.0f USDT!",
                    si.symbol, si.side, si.current_stage, roi, ROI_TRIGGER, float(add_amount),
                )
                result = _exec.add_position_margin(si.id, amount=add_amount)
                _mark_done(si.symbol, si.side)
                added += 1
                results.append({
                    "symbol": si.symbol,
                    "side": si.side,
                    "stage": si.current_stage,
                    "roi_pct": roi,
                    "added_usdt": float(add_amount),
                    "strategy_id": si.id,
                })
                logger.info(
                    "[auto_add_margin] ✅ v220 증거금 추가 성공: %s %s +%.0f USDT (청산가 상승!)",
                    si.symbol, si.side, float(add_amount),
                )
            except ValueError as _ve:
                # 검증 실패 (CROSS 모드 등!) = 명확한 에러!
                logger.warning(
                    "[auto_add_margin] ❌ v220 %s %s 검증 실패: %s",
                    si.symbol, si.side, _ve,
                )
                skipped += 1
                # CROSS 모드 등 = dedup 마크 (반복 API 절약!)
                _mark_done(si.symbol, si.side)
            except Exception as _e:
                logger.warning(
                    "[auto_add_margin] ❌ v220 %s %s 실패: %s",
                    si.symbol, si.side, _e,
                )
                skipped += 1

        logger.info(
            "[auto_add_margin] 완료: added=%d skipped=%d",
            added, skipped,
        )
        return {
            "added": added,
            "skipped": skipped,
            "results": results,
        }
    except Exception as e:
        logger.exception("[auto_add_margin] 실행 실패: %s", e)
        return {"error": str(e), "added": 0}
    finally:
        db.close()
