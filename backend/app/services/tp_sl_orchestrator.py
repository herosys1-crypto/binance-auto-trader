import logging
import time
from decimal import Decimal, InvalidOperation
from typing import Any
from app.core.redis_client import get_redis_client
from app.core.redis_lock import redis_lock, RedisLockError
from app.core.strategy_status import TOTAL_TP_LEVELS   # Fix 186: TP 단계 수 단일 진실

# 🚨 Fix 187: 거래소 최소 주문 명목가 (Binance USD-M 선물 기준 5 USDT).
#   이보다 작은 청산은 거절되어 TP 사다리가 그 자리에서 멈춘다.
MIN_CLOSE_NOTIONAL = Decimal("5")

# 🚨 2026-06-07 hotfix: 자동 TP total_capital 차감 fix (어제 PR) 에서 logger 사용했으나
# 모듈 level logger 정의 누락 → NameError: name 'logger' is not defined
# → 모든 자동 TP 평가 실패 → 사장님 자본 보호 critical 영향!
# 즉시 fix: 표준 logging 패턴 적용.
logger = logging.getLogger(__name__)
FULL_TP_STYPES = frozenset({"pump_flipi4", "pump_flipg1", "newpeak_ladder"})   # 🎯 Fix 544: TP1 에서 전량 익절하도록 설계한 유형(strategy_type) — v127 안전망 예외 · Fix 548 부터는 그 전에 열린 1배 인스턴스만
from app.core.risk_constants import (
    CRISIS_QTY_RATIO_DEFAULT as _CRISIS_QTY_RATIO_DEFAULT,
    CRISIS_RATIO_KEYS as _CRISIS_RATIO_KEYS,
    DEFAULT_STEP_SIZE_FALLBACK,
    DEFAULT_TP_QTY_RATIO_PCT,
    FULL_CLOSE_RATIO,
    LEVERAGE_FALLBACK,
    PERCENT_DENOMINATOR,
    QTY_PRECISION,
    TP_FINAL_QTY_RATIO_PCT,
    USDT_PRICE_PRECISION,
)
from app.models.risk_event import RiskEvent
from app.observability.metrics import strategy_runs_total, strategy_stop_loss_total, strategy_take_profit_total
from app.repositories.strategy_repository import StrategyRepository
from app.services.execution_service import EmergencyCloseInProgress, ExecutionService
from app.services.notification_service import NotificationService
from app.services.risk_service import RiskService

# 2026-05-14 Phase 2 centralize: 위 상수 모두 app.core.risk_constants 에서 import.
# _CRISIS_QTY_RATIO_DEFAULT / _CRISIS_RATIO_KEYS 는 backward compat 을 위해 alias 유지
# (test_crisis_qty_ratios_resolver.py 가 이 이름으로 import).


def _resolve_crisis_qty_ratios(override: Any) -> dict[str, Decimal]:
    """template.crisis_qty_ratios JSONB → {TP1..TP4: Decimal} 머지.

    - override 가 None / 빈 dict → 전체 default
    - 일부 키만 있으면 나머지는 default
    - invalid 값 (음수, 100 초과, 비숫자) 도 default fallback
    - 알 수 없는 키는 무시 (TP5 등은 크라이시스에서 사용 안 함)
    """
    out = dict(_CRISIS_QTY_RATIO_DEFAULT)
    if not override or not isinstance(override, dict):
        return out
    for key in _CRISIS_RATIO_KEYS:
        if key not in override:
            continue
        raw = override[key]
        try:
            val = Decimal(str(raw))
        except (InvalidOperation, TypeError, ValueError):
            continue  # invalid → default 유지
        if val < 0 or val > 100:
            continue  # 범위 밖 → default 유지
        out[key] = val
    return out


class TPSLOrchestratorService:
    def __init__(self, db, *, api_key: str, api_secret: str, is_testnet: bool = False) -> None:
        self.db = db
        self.strategy_repo = StrategyRepository(db)
        self.risk_service = RiskService(db)
        self.notification_service = NotificationService(db)
        self.execution_service = ExecutionService(db, api_key=api_key, api_secret=api_secret, is_testnet=is_testnet)

    def run_for_strategy(self, strategy_id: int) -> None:
        redis_client = get_redis_client()
        try:
            with redis_lock(redis_client, f"lock:strategy:{strategy_id}:tp_sl", ttl_seconds=20, wait_timeout_seconds=0):
                strategy = self.strategy_repo.get_strategy(strategy_id)
                if not strategy or strategy.status in {"WAITING","REENTRY_READY","CLOSED","STOPPING"}:
                    return
                # SHORT 포지션은 current_position_qty 가 음수로 저장됨 (예: -0.002).
                # 이전 버전은 `<= 0` 으로 체크해서 SHORT 전략을 모두 건너뛰는 버그가 있었음.
                # abs() 로 바꿔 LONG/SHORT 양쪽 모두 정상 동작하도록 수정.
                if strategy.current_position_qty is None or abs(Decimal(str(strategy.current_position_qty))) == 0:
                    return
                strategy_runs_total.labels(side=strategy.side, status=strategy.status).inc()
                # 📐 Fix 548: 급등 정점 1번·3번 — 손절 바로 앞에서 포지션 확장 한 번 (다른 가족은 첫 줄에서 돌아온다)
                from app.services.pump_flip_extend import maybe_extend
                if maybe_extend(self.db, strategy, self.execution_service, self.risk_service):
                    return
                # 🚨 2026-06-24 손실 한도 강제 청산 (FORCE_SL_LOSS_LIMIT_SPEC) — 기존 SL 보다 먼저!
                # 사장님 전역 옵션 (롱 기본 ON -10% / 숏 기본 OFF). 기존 SL(-80~90%)보다 빡빡하므로
                # 켜져 있으면 먼저 발동. 아무 단계에서나 발동 (물타기 전 손절). 가격 없으면 청산 X.
                if self.risk_service.evaluate_force_stop_loss(strategy.id):
                    self._execute_force_stop_loss(strategy)
                    return
                # 정상 모드 -80~90% 손절 검사 (모든 단계 진입 후에만 발동)
                if self.risk_service.evaluate_stop_loss(strategy.id):
                    self._execute_stop_loss(strategy)
                    return
                tp_level = self.risk_service.evaluate_take_profit_level(strategy.id)
                if tp_level is None:
                    return
                # 사용자 기획 변경 (2026-04-29): 크라이시스 모드도 TP1~4 정규 경로 사용.
                # _execute_take_profit 내부에서 크라이시스이면 qty ratio override (25/25/50/100).
                # risk_service.evaluate_take_profit_level 이 크라이시스 시 임계치를 5/10/15/20% 로 override.
                # 이미 동일 단계 또는 더 높은 단계가 실행됐으면 스킵
                # A12 fix (audit 2026-05-02): TP5_DONE_PARTIAL 누락 — TP5 가 마지막 활성 TP 가
                # 아닌 케이스 (예: tp1~5 모두 활성 + 사용자 ratio < 100%) 에서 부분 청산 후
                # progression 추적이 끊어지는 미세 버그. 이전엔 TP5 발동 후 status="COMPLETED" 만
                # 처리되어 TP5_DONE_PARTIAL 상태가 빠져있었음.
                # 2026-05-06: TP1~10 progression 동적 (10단계 익절 확장).
                done_levels_progression = [
                    f"TP{n}_DONE_PARTIAL" for n in range(1, TOTAL_TP_LEVELS + 1)
                ] + ["COMPLETED"]   # Fix 186
                tp_level_index = {
                    f"TP{n}": n - 1 for n in range(1, TOTAL_TP_LEVELS + 1)
                }.get(tp_level, -1)   # Fix 186
                cur_status = (strategy.status or "").upper()
                cur_index = -1
                for i, lab in enumerate(done_levels_progression):
                    if cur_status == lab:
                        cur_index = i
                        break
                if tp_level == "TRAILING_TP" and strategy.status != "COMPLETED":
                    self._execute_take_profit(strategy, "TRAILING_TP")
                elif tp_level_index >= 0 and tp_level_index > cur_index and strategy.status != "COMPLETED":
                    self._execute_take_profit(strategy, tp_level)
        except RedisLockError:
            return

    def _execute_take_profit(self, strategy, level: str) -> None:
        from app.models.strategy_template import StrategyTemplate
        from app.models.symbol import Symbol
        from sqlalchemy import select

        _qty_adjust_reason: str | None = None   # Fix 414: 최소 주문 규칙으로 수량을 의도적으로 바꿨으면 그 사유 (감사 등급에 씀)
        _qty_adjust_close: Decimal | None = None  # 그 조정이 의도한 청산 수량 — 실제가 이것과 같을 때만 INFO (교차 감사)
        # SHORT 면 음수로 저장되어 있으므로 abs() 로 양수 quantity 확보.
        current_qty = abs(Decimal(str(strategy.current_position_qty)))
        tpl = self.db.get(StrategyTemplate, strategy.strategy_template_id)
        # 템플릿의 qty_ratio 우선 사용. 없으면 기본값 폴백.
        # Fix 186: 상수 참조로 통일 — 같은 파일에 10 기준과 20 기준이 공존하던 것을 정리 (헌법 101)
        ratio_attr = {f"TP{n}": f"tp{n}_qty_ratio" for n in range(1, TOTAL_TP_LEVELS + 1)}
        # 🚀 v118 (2026-07-22): TP20 확장 + 균일 25% (사장님 자율!)
        # v117: TP10 = 100% 제거!
        # v118: 20단계 확장 = TP1~20 모두 균일 25%!
        default_ratio = {f"TP{n}": DEFAULT_TP_QTY_RATIO_PCT for n in range(1, TOTAL_TP_LEVELS + 1)}
        # 크라이시스 모드 qty ratio (사용자 기획 default):
        # TP1=25%, TP2=25%, TP3=50% of remaining, TP4=100% of remaining
        # 2026-05-04 (alembic 0009): template.crisis_qty_ratios JSONB override 가능.
        # 일부 키만 채워도 나머지는 default 사용. invalid 값은 default fallback.
        crisis_qty_ratio = _resolve_crisis_qty_ratios(getattr(tpl, "crisis_qty_ratios", None))

        # 사용자 기획 v6 (2026-05-12 밤): last_active_tp shortcut 폐지.
        # 이전 (#80, 2026-04-30): 「마지막 enabled TP 발동 시 잔량 100% 청산」 안전망.
        #   문제: 사용자가 TP1~3 만 enable + 사용자 의도 TP3 후 trailing 인데, TP3 가
        #         last_active_tp → 100% 청산 → status COMPLETED → trailing 영원히 X.
        # 신규 정책: TPs 가 균일 25% (TP10 만 default 100%) — 잔량 보유 → trailing 기회.
        #   대안 안전망: TP10 default 100% + crisis 모드 + SL -50% + 사용자 수동 stop.
        #   사용자가 TP3 만 enable + trailing 발동 안 하는 시나리오 우려시 → 명시적
        #   tp3_qty_ratio = 100 으로 setting (코드는 사용자 setting 우선).
        # 🌟 2026-06-09 v8 사장님 BEATUSDT 사례로 v7 폐기!
        # 사장님 분명한 의도: 'tp3 정상 익절후 계속 유지하고 tp4를 못가도 최고가 대비 -15% 빠져야 익절청산'
        # = TP3 후 = 25% 청산 + 잔량 유지 + 트레일링 작동
        # = 트레일링 발동 조건 = stage>=1 로 완화 (= 1단계만 진입해도 트레일링 가능)
        # v7 코드 영구 폐기 (= 모든 TP = 25% 청산, TP10만 100%)
        v7_short_exit = False  # 영구 비활성화

        if level == "TRAILING_TP":
            close_ratio = FULL_CLOSE_RATIO  # 트레일링은 항상 100% (v6 변경 없음)
        elif strategy.crisis_mode_triggered_at and level in crisis_qty_ratio:
            close_ratio = crisis_qty_ratio[level] / PERCENT_DENOMINATOR
        else:
            # 🚨 v126 사장님 CRITICAL fix: auto-extended TP → default 강제!
            # 사장님 #505 DEXEUSDT: TP10 = template 100% 청산 → 종료 (원한 TP20까지 X!)
            # 이제: template.tpN_percent = null 이면 = TP도 auto-extended = qty_ratio도 default!
            level_n_str = level.replace("TP", "") if level.startswith("TP") else ""
            level_n = int(level_n_str) if level_n_str.isdigit() else None
            pct_attr = f"tp{level_n}_percent" if level_n else None
            is_auto_extended = (
                level_n is not None
                and tpl is not None
                and pct_attr is not None
                and getattr(tpl, pct_attr, None) is None
            )
            if is_auto_extended:
                # auto-extended = template 값 무시 + default (25%) 사용!
                ratio_pct = default_ratio.get(level, DEFAULT_TP_QTY_RATIO_PCT)
            else:
                attr = ratio_attr.get(level)
                tpl_val = getattr(tpl, attr, None) if tpl and attr else None
                ratio_pct = Decimal(str(tpl_val)) if tpl_val is not None else default_ratio.get(level, DEFAULT_TP_QTY_RATIO_PCT)
            # 🚨 2026-07-24 v127 CRITICAL safety net: 옛 template의 tp{n}_qty_ratio=100 잔재!
            #   사장님 #505 DEXEUSDT 사고: 옛 template = TP10 qty_ratio=100 = 전량 청산!
            #   v126 auto-extend가 TP20까지 확장하지만, tp{n}이 template의 마지막 명시된 TP인 경우
            #   = 사장님이 옛 "마지막 100% 세팅" 그대로 유지 → TP20 도달 전에 조기 종료!
            #   fix: 최종 명시 TP (level_n) 이 20 아니고 (auto-extend로 뒤에 더 있음) + qty_ratio 100%면
            #        = 옛 잔재로 판단 → default (25%) override!
            # 🎯 Fix 544: 「첫 익절 전량」으로 설계한 가족은 100 이 잔재가 아니라 의도다 → 그대로 쓴다.
            if (level_n is not None and level_n < TOTAL_TP_LEVELS
                    and ratio_pct >= Decimal("100") and tpl is not None
                    and getattr(tpl, "strategy_type", None) not in FULL_TP_STYPES):
                # 이 TP 이후 auto-extended TP 있는지 확인 (다음 TP가 tp{n+1}_percent = NULL 인지)
                has_extended_after = any(
                    getattr(tpl, f"tp{nn}_percent", None) is None
                    for nn in range(level_n + 1, TOTAL_TP_LEVELS + 1)
                )
                if has_extended_after:
                    logger.warning(
                        "[tp_sl v127 safety] 옛 template qty_ratio=100 잔재 감지 = default (25) override! "
                        "strategy=%s level=%s tpl_val=%s → 25 (사장님 #505 재발 방지!)",
                        strategy.id, level, ratio_pct,
                    )
                    ratio_pct = default_ratio.get(level, DEFAULT_TP_QTY_RATIO_PCT)
            close_ratio = ratio_pct / PERCENT_DENOMINATOR
        if close_ratio >= FULL_CLOSE_RATIO:
            close_qty = current_qty
        else:
            # Bug #11 fix (2026-04-29): step_size 단위로 floor.
            # 이전 버전은 0.00000001 (8자리) 로 quantize 했는데, 실제 거래소는
            # 심볼별 LOT_SIZE 의 stepSize 를 따라야 함 (예: BTCUSDT=0.001).
            # 너무 정밀한 수량을 보내면 -1111 "Precision is over the maximum"
            # 에러로 거절됨. 이제 심볼의 step_size 로 floor 한다.

            # 2026-06-05 사장님 사상 옵션 B v2 (사장님 명시):
            # "TP1 부터 익절은 포지션과 증거금 포함해서 전체금액에 25%씩 익절
            #  중간에 수동포지션과 증거금 추가한 금액모두를 기준으로 하는겁니다."
            #
            # = TP 청산 기준 = max(DB total_capital, Binance isolated_margin)
            # - DB total_capital = 사장님 strategy 생성 시 입력 (✏️ 수정 가능)
            # - Binance isolated_margin = 실 lock 마진 (단계 진입 + 증거금 + 수동 포지션 추가 모두 포함)
            # - 사장님이 어디서 추가하든 = 둘 중 큰 값 사용 = 사장님 노력 100% 보호
            #
            # 청산 수량 계산:
            #   qty_based = current_qty × close_ratio (옛 거래소 표준)
            #   effective_margin = max(total_capital, latest_isolated_margin)
            #   capital_based = (effective_margin × close_ratio × leverage) / avg_entry
            #   raw_qty = max(qty_based, capital_based)  ← 사장님 의도 정확
            #   close_qty = min(raw_qty, current_qty)    ← 보유 초과 방지
            qty_based = current_qty * close_ratio
            avg_entry = Decimal(str(strategy.avg_entry_price or 0))
            sLev = Decimal(str(strategy.leverage or 1))
            sCap = Decimal(str(strategy.total_capital or 0))

            # 2026-06-05 사장님 보호 안전장치 (옵션 B):
            # 수동 익절 후 1시간 동안 = qty_based 만 사용 (capital_based skip)
            # 이유: 사장님이 수동 청산 (예: 80%) 후 = 잔여 qty 작음 → capital_based 초과 시
            # 다음 자동 TP = 전체 청산 → 사장님 "잔여 유지" 의도 위배.
            # Redis flag (TTL 1h) 로 일시 보호 → 1h 후 = PR #88 정상 로직 복귀.
            manual_tp_protect_active = False
            try:
                from app.core.redis_client import get_redis_client
                redis = get_redis_client()
                if redis.exists(f"manual_tp_protect:strategy:{strategy.id}"):
                    manual_tp_protect_active = True
            except Exception:
                pass  # Redis 실패 = 정상 PR #88 로직 사용

            # Position 의 최신 isolated_margin (reconcile_worker 가 매 사이클 갱신)
            # 사장님이 Binance UI 직접 추가한 증거금/포지션도 isolated_margin 에 즉시 반영
            from app.models.position import Position as _Position
            latest_pos = self.db.execute(
                select(_Position)
                .where(_Position.strategy_instance_id == strategy.id)
                .order_by(_Position.id.desc())
                .limit(1)
            ).scalars().first()
            # 💼 Fix 530: 출처별 격리 지갑 (POSITION_RISK_SYNC 칸 = 지갑 + 미실현 → 이익 구간 TP1 25% 가 30.63% 로 청산됐다)
            from app.services.isolated_wallet import wallet_from_snapshot
            binance_isolated = (
                wallet_from_snapshot(
                    source=latest_pos.source,
                    isolated_margin=latest_pos.isolated_margin,
                    unrealized_pnl=latest_pos.unrealized_pnl,
                ) if latest_pos else None
            ) or Decimal("0")

            # 🚨 2026-06-10 v19 사장님 critical silent bug fix (VELVETUSDT 사례!):
            # 옛 옵션 B v2 (2026-06-05): effective_margin = max(DB total_capital, Binance isolated)
            # = silent bug 원인! 사장님 사상 + 단계 미진입 strategy = 전량 청산!
            #
            # 사장님 VELVETUSDT (= 발견 사례):
            #   1단계만 진입 (current_qty=245), total_capital=1300 (= 4단계 전체!)
            #   capital_based = (1300 × 0.25 × 2) / 0.41 = 1576
            #   raw_qty = max(61.25, 1576) = 1576 → min(245) = 245 = 전량!
            #   = 사장님 TP1 25% 의도 위배 = silent bug!
            #
            # 신 fix v19 (사장님 사상 진짜 정확):
            # effective_margin = binance_isolated 만 사용 (= 실 사용 마진)
            # = 미진입 단계 자본 영향 X
            # = 사장님 수동 증거금 추가 = isolated_margin 즉시 반영 = 옛 의도 보호
            # = TP1 25% = 진짜 25% (= 사장님 의도 정확)
            if binance_isolated > 0:
                # 사장님 실 사용 마진 (= 정확!) — 진입 + 수동 추가 모두 포함
                effective_margin = binance_isolated
            else:
                # binance_isolated 없으면 = 옛 fallback (= total_capital, 단 1단계만 진입한 비율로)
                # = current_qty × avg_entry / leverage = 실 사용 추정
                if avg_entry > 0 and sLev > 0:
                    effective_margin = (current_qty * avg_entry) / sLev
                else:
                    effective_margin = sCap  # 최종 fallback

            if manual_tp_protect_active:
                # 사장님 수동 청산 후 1h 보호 모드 — qty_based 만 사용 (잔여 유지)
                raw_qty = qty_based
                self.db.add(RiskEvent(
                    strategy_instance_id=strategy.id,
                    event_type="MANUAL_TP_PROTECT_APPLIED",
                    severity="INFO",
                    title=f"🛡 수동 청산 후 보호 ({level}) — qty 기준만 적용",
                    message=(
                        f"사장님 최근 수동 청산 (1h 이내) → 잔여 유지 보호 모드. "
                        f"TP {level} 청산 = qty_based ({qty_based:.4f}) 만 사용 "
                        f"(capital_based {(effective_margin * close_ratio * sLev / avg_entry):.4f} skip)."
                    ),
                ))
            elif avg_entry > 0 and sLev > 0 and effective_margin > 0:
                # PR #88 정상 로직: 자본 기준 = max(qty, capital) 채택
                capital_based = (effective_margin * close_ratio * sLev) / avg_entry
                raw_qty = max(qty_based, capital_based)
                # 보유 초과 방지 (current_qty 보다 클 수 없음 — Binance 실 보유)
                if raw_qty > current_qty:
                    raw_qty = current_qty
            else:
                # 자본/평단/lev 정보 없으면 fallback = 옛 qty 기준
                raw_qty = qty_based

            sym = self.db.execute(select(Symbol).where(Symbol.symbol == strategy.symbol)).scalars().first()
            step = Decimal(str(sym.step_size)) if sym and sym.step_size and sym.step_size > 0 else DEFAULT_STEP_SIZE_FALLBACK
            # floor to step: floor(raw / step) * step
            close_qty = (raw_qty // step) * step
            # 2026-05-14 fix (사용자 #40 BUSDT 후속): step_size flooring 으로 close_qty=0 이 되면
            # 「3단계 익절」 같은 사용자 기획대로 진행 안 됨 (TP partial close 누락).
            # 잔량이 step_size 이상이면 최소 1 step 보장 — 사용자 「3건 익절」 의도 충족.
            # 잔량 자체가 1 step 미만이면 (이미 거의 청산됨) close 진행 안 함 (current_qty 부족).
            # ══════════════════════════════════════════════════════════════
            # 🚨 Fix 187 (2026-08-27): 잔량이 **최소 주문 명목가 미만**이면 전량 청산.
            #
            # 각 TP 는 「잔량의 25%」를 청산하므로 명목가가 복리로 줄어든다:
            #     투입 600U × 2x = 명목 1200U → TP15 5.35U → TP16 4.0U → …
            # 거래소 최소 주문 명목가(≈5 USDT) 아래로 내려가면 주문이 거절되고,
            # 그 TP 는 **영원히 완료되지 않아 사다리가 그 자리에서 멈춘다**
            # (예외는 run_workers:65 가 삼키므로 조용히 멈춘다).
            # TP20 확장(Fix 186) 으로 뒤쪽 단계를 실제로 쓰게 되면서 현실 문제가 됐다.
            #
            # 남은 조각을 더 쪼개는 것은 의미가 없으므로 **그 자리에서 전량 청산**한다.
            # 청산분 또는 청산 후 잔량 중 하나라도 최소 명목가 미만이면 적용.
            # ══════════════════════════════════════════════════════════════
            try:
                from app.services.mark_price_cache import get_mark_price
                _px = get_mark_price(strategy.symbol)
                if _px and _px > 0 and close_qty > 0:
                    _close_nom = close_qty * Decimal(str(_px))
                    _rest_nom = (current_qty - close_qty) * Decimal(str(_px))
                    if _close_nom < MIN_CLOSE_NOTIONAL or _rest_nom < MIN_CLOSE_NOTIONAL:
                        _qty_adjust_reason = (f"최소 주문 명목가 {MIN_CLOSE_NOTIONAL}U 미만(청산 {float(_close_nom):.2f}U · "
                                              f"잔여 {float(_rest_nom):.2f}U) → 전량 청산 (Fix 187)")
                        _qty_adjust_close = current_qty
                        logger.info(
                            "[tp_sl Fix187] %s %s: 잔량이 최소 주문 명목가 미만 "
                            "(청산 %.2fU / 잔여 %.2fU < %s) → 전량 청산",
                            strategy.symbol, level, float(_close_nom), float(_rest_nom),
                            MIN_CLOSE_NOTIONAL,
                        )
                        close_qty = current_qty
            except Exception as _mn_e:   # 가격 조회 실패 = 기존 동작 유지 (fail-open)
                logger.debug("[tp_sl Fix187] 최소 명목가 검사 skip: %s", _mn_e)
            if close_qty <= 0 and current_qty >= step:
                close_qty = step  # 최소 1 lot 보장
                _qty_adjust_reason = f"계산 수량이 step({step}) 미만 → 1 step 보장"
                _qty_adjust_close = step
                # WARN 기록 — fee 손실 인지 + 사용자 알림
                self.db.add(RiskEvent(
                    strategy_instance_id=strategy.id,
                    event_type="TP_MIN_STEP_ENFORCED",
                    severity="INFO",
                    title=f"⚙️ {level} 최소 step 보장",
                    message=(
                        f"{level} 청산 비율 {close_ratio*100:.1f}% × 잔량 {current_qty} = {raw_qty} 가 "
                        f"step_size ({step}) 미만 → 1 step ({step}) 으로 보장. "
                        f"사용자 「TP 단계별 진행」 의도 유지."
                    ),
                ))
                self.db.flush()
        if close_qty <= 0:
            return
        # 실제 청산 체결 — 반환된 order 의 avg_price 가 진짜 청산 단가 (mark 보다 정확).
        # 2026-05-08 #120 fix: 다른 caller (manual stop, admin cleanup) 가 이미 청산 중이면
        # idempotency lock 이 EmergencyCloseInProgress 발생 → 다음 cycle 에 재평가.
        try:
            close_order = self.execution_service.emergency_close_position(strategy.id, quantity=close_qty, purpose="take_profit")   # Fix 492b: 익절 = 허용
        except EmergencyCloseInProgress:
            return  # 다른 caller 가 청산 중 — status/qty 변경 없이 대기, 다음 cycle 재평가
        # 청산 후 남은 수량 계산
        remaining_qty = (current_qty - close_qty).quantize(QTY_PRECISION)

        # 🌟 2026-06-10 v20 사장님 critical: TP 청산 실시간 자동 분석 (silent bug 영구 차단)
        # = 의도 % vs 실제 % 자동 비교 → 차이 > 5% = WARN / > 20% = CRITICAL
        # = trade_anomaly_monitor worker 가 = 매 5분 분석 + Telegram (1h dedup)
        # = 사장님 자본 보호 = silent bug 즉시 감지
        try:
            expected_close_pct = float(close_ratio * 100)
            actual_close_pct = float((close_qty / current_qty) * 100) if current_qty > 0 else 0
            # Fix 414: 최소 주문 규칙으로 의도적으로 바꾼 수량이 실제와 같으면 그 의도가 기준이다 (다르면 기존 기준 그대로)
            if _qty_adjust_reason and _qty_adjust_close is not None and close_qty != _qty_adjust_close:
                _qty_adjust_reason = None
            pct_diff = abs(expected_close_pct - actual_close_pct)
            # severity 결정 (= 사장님 안전 임계)
            # 🧾 Fix 414: 거래소 최소 주문 규칙 때문에 「의도적으로」 수량을 바꾼 경우는 결함이 아니다 — 10 USDT 단일 진입(20U 명목)은
            #   TP1 25% = 5U 라 항상 전량 청산된다. 그걸 CRITICAL 로 알리면 진짜 CRITICAL 이 묻힌다.
            if _qty_adjust_reason:
                _severity = "INFO"
            elif pct_diff > 20:
                _severity = "CRITICAL"  # 의도 vs 실제 = 큰 차이 (= silent bug 가능성)
            elif pct_diff > 5:
                _severity = "WARN"
            else:
                _severity = "INFO"  # 정상
            self.db.add(RiskEvent(
                strategy_instance_id=strategy.id,
                event_type="TP_EXECUTION_AUDIT",
                severity=_severity,
                title=f"📊 TP 청산 audit ({_severity}) — #{strategy.id} {strategy.symbol} {level}",
                message=(
                    f"TP 청산 의도 vs 실제 자동 분석 (v20):\n"
                    f"  • TP level: {level}\n"
                    f"  • 의도 % (close_ratio): {expected_close_pct:.2f}%\n"
                    f"  • 실제 % (close_qty/current_qty): {actual_close_pct:.2f}%\n"
                    f"  • 차이: {pct_diff:.2f}%\n"
                    f"  • current_qty: {current_qty}\n"
                    f"  • close_qty: {close_qty}\n"
                    f"  • remaining_qty: {remaining_qty}\n"
                    f"  • current_stage: {strategy.current_stage}\n"
                    f"  • avg_entry: {strategy.avg_entry_price}\n"
                    f"  • total_capital: {strategy.total_capital}\n\n"
                    f"{('ℹ️ 의도된 조정: ' + _qty_adjust_reason) if _qty_adjust_reason else ('🚨 silent bug 가능성 = 사장님 즉시 확인!' if _severity == 'CRITICAL' else ('⚠️ 차이 발생 = 검토 권장' if _severity == 'WARN' else '✅ 정상'))}"
                ),
                event_payload={
                    "level": level,
                    "expected_pct": expected_close_pct,
                    "actual_pct": actual_close_pct,
                    "pct_diff": pct_diff,
                    "current_qty": str(current_qty),
                    "close_qty": str(close_qty),
                    "remaining_qty": str(remaining_qty),
                    "current_stage": strategy.current_stage,
                    "avg_entry": str(strategy.avg_entry_price or 0),
                    "total_capital": str(strategy.total_capital or 0),
                },
            ))
            self.db.flush()
        except Exception as _e:
            logger.warning("[tp-audit] RiskEvent 기록 실패 (= 청산 자체는 정상 진행): %s", _e)
        # 상태 진행 — 2026-05-06: TP1~10 동적 (10단계 익절 확장).
        is_final = (level == "TRAILING_TP" or close_ratio >= FULL_CLOSE_RATIO)
        if level == "TRAILING_TP":
            strategy.status = "COMPLETED"
        elif level.startswith("TP") and level[2:].isdigit():
            n = int(level[2:])
            if 1 <= n <= TOTAL_TP_LEVELS:   # 🚨 Fix 186: 10 이면 TP11 체결이
                #   else → COMPLETED + total_capital=0 인데 거래소엔 잔량이 남아
                #   SL·트레일링이 전부 정지하고 고아 판정 → Kill-Switch 로 이어진다.
                strategy.status = f"TP{n}_DONE_PARTIAL" if not is_final else "COMPLETED"
            else:
                strategy.status = "COMPLETED"  # 알 수 없는 level → safe COMPLETED
        else:
            strategy.status = "COMPLETED"
        if strategy.status == "COMPLETED":
            strategy.reentry_ready = False
            self.risk_service.reset_peak_pnl(strategy.id)
            # 🚨 2026-06-06: COMPLETED 시 = 모든 자본 회수 = total_capital = 0
            # = 잔여 strategy 의 운용 가용 잔액 정확 (전체 자본 회수 반영)
            strategy.total_capital = Decimal("0")
        else:
            # 🚨 2026-06-06 critical fix (사장님 직접 발견 — 사장님 사상 PR #56 대칭):
            # 자동 TP (TP1/2/3...) 청산 시 = total_capital 자동 차감 (수동 익절 PR 와 동일 정책).
            #
            # 사장님 사상 (manual-tp PR 와 동일):
            #   "포지션 2760에 10%면 276이고... 합하면 약 900 정도 잔고에 남아야 해"
            # = 자동 TP 도 사장님 자본 회수 → total_capital 즉시 차감 필수.
            #
            # 차감 공식 (close_ratio = TP 의 청산 비율, 예: TP1 25% = 0.25):
            #   new_total_capital = old_total_capital × (1 - close_ratio)
            #
            # 예: TP1 (25%) 발동, total_capital 2,760 USDT
            #   → 신 total_capital = 2,760 × 0.75 = 2,070 USDT (회수 690)
            # 다음 TP2 (25%) 발동:
            #   → 신 total_capital = 2,070 × 0.75 = 1,553 USDT (회수 518)
            #
            # 효과:
            # - 자동 TP 발동 시 = 사장님 운용 가용 잔액 즉시 정확
            # - 다음 자동 TP 의 청산 비율 = 차감된 capital 기준 (정확)
            # - 사장님 사상 PR #56 대칭 완성 (추가 + 청산 양방향 모두)
            try:
                old_total_capital = Decimal(str(strategy.total_capital or 0))
                if old_total_capital > 0 and close_ratio > 0:
                    new_total_capital = old_total_capital * (Decimal("1") - close_ratio)
                    strategy.total_capital = new_total_capital
                    logger.info(
                        "[tp-deduct] total_capital deducted strategy_id=%s level=%s "
                        "old=%s close_ratio=%s new=%s recovered=%s",
                        strategy.id, level, old_total_capital, close_ratio,
                        new_total_capital, (old_total_capital - new_total_capital),
                    )
            except Exception as _e:
                logger.warning(
                    "[tp-deduct] total_capital 차감 실패 strategy_id=%s level=%s err=%s",
                    strategy.id, level, _e,
                )
        self.db.commit()
        strategy_take_profit_total.labels(symbol=strategy.symbol, side=strategy.side, level=level).inc()

        # 손익 금액 + 수익률 계산 — 실제 청산가(close_order.avg_price) 기준 (mark 보다 정확)
        # 2026-05-03 강화 v2: stream EXIT FILLED 이벤트 도착 대기 (최대 1초 retry)
        # 시장가 즉시 체결 시 Binance 응답이 avgPrice=0 으로 올 수도. stream 이 0.5~1초
        # 안에 갱신함. 그 동안 짧게 wait + db.refresh 로 정확값 확보.
        avg_exit_price = None
        realized_pnl = None
        pnl_pct = None
        try:
            avg_entry = Decimal(str(strategy.avg_entry_price)) if strategy.avg_entry_price else None
            exit_px = None
            if close_order:
                # Retry chain: 200ms 간격으로 5회 (총 최대 1초) — stream EXIT FILLED 이벤트 대기
                for attempt in range(5):
                    # 1순위: close_order.avg_price
                    if close_order.avg_price and Decimal(str(close_order.avg_price)) > 0:
                        exit_px = Decimal(str(close_order.avg_price))
                        break
                    # 2순위: close_order.price (market order 즉시 체결 시 fill price)
                    if close_order.price and Decimal(str(close_order.price)) > 0:
                        exit_px = Decimal(str(close_order.price))
                        break
                    # 다음 시도 전 대기 + DB refresh (stream 갱신 기다림)
                    if attempt < 4:
                        time.sleep(0.2)
                        try:
                            self.db.refresh(close_order)
                        except Exception as _e:
                            logger.warning("[#13] db.refresh(close_order) failed strategy=%s: %s", strategy.id, _e)
            # 마지막 fallback: latest_position.mark_price (stream 까지 fail 시 추정)
            if exit_px is None:
                from app.repositories.position_repository import PositionRepository
                latest_pos = PositionRepository(self.db).latest_by_strategy(strategy.id)
                if latest_pos and latest_pos.mark_price:
                    exit_px = Decimal(str(latest_pos.mark_price))
            if avg_entry and exit_px and avg_entry > 0:
                leverage = Decimal(str(strategy.leverage)) if strategy.leverage else LEVERAGE_FALLBACK
                if strategy.side == "LONG":
                    raw_pct = (exit_px - avg_entry) / avg_entry * PERCENT_DENOMINATOR
                    realized_pnl = (close_qty * (exit_px - avg_entry)).quantize(USDT_PRICE_PRECISION)
                else:  # SHORT
                    raw_pct = (avg_entry - exit_px) / avg_entry * PERCENT_DENOMINATOR
                    realized_pnl = (close_qty * (avg_entry - exit_px)).quantize(USDT_PRICE_PRECISION)
                pnl_pct = (raw_pct * leverage).quantize(USDT_PRICE_PRECISION)
                avg_exit_price = exit_px
        except Exception as _e:
            logger.warning("[#13] TP pnl_pct 계산 실패 strategy=%s level=%s: %s", strategy.id, level, _e)

        self.notification_service.send_take_profit_alert(
            strategy_instance_id=strategy.id, symbol=strategy.symbol, side=strategy.side, level=level,
            realized_pnl=realized_pnl, avg_exit_price=avg_exit_price, pnl_pct=pnl_pct,
            closed_qty=close_qty, remaining_qty=remaining_qty,
        )


    RESIDUE_MAX_WAIT_KEY = "stage_residue_max_wait_hours"     # Fix 363: 잔량 대기 상한 (시간), 기본 24 (Claude 가 정함)
    RESIDUE_MAX_WAIT_DEFAULT = 24.0

    def _residue_max_wait_hours(self) -> float:
        try:
            from app.models.system_setting import SystemSetting
            row = self.db.get(SystemSetting, self.RESIDUE_MAX_WAIT_KEY)
            if row is None or row.value in (None, "") or not str(row.value).strip():
                return self.RESIDUE_MAX_WAIT_DEFAULT
            v = float(str(row.value).strip())
            return v if 1.0 <= v <= 720.0 else self.RESIDUE_MAX_WAIT_DEFAULT
        except Exception:  # noqa: BLE001
            return self.RESIDUE_MAX_WAIT_DEFAULT

    RESIDUE_CLOCK_EVENTS = ("ADD_POSITION_PRESERVE", "ADD_POSITION_TP_RESET", "FORCE_SL_PARTIAL_TRIM")

    def _residue_clock_anchor(self, strategy):
        """Fix 363b/364c: 잔량 시계의 기준 시각 = max(마지막 단계 체결, 마지막 추가(피라미딩), 마지막 부분손절).
        추가 → −5% 부분손절 → 잔량 이 반복되는 Fix 364 루프에서 옛 RESIDUE_KEPT(24h 전) 때문에 방금 생긴 잔량이 첫 사이클에 전량 청산되던 것(C3)."""
        from sqlalchemy import func, select
        cands = []
        try:
            from app.models.strategy_stage_plan import StrategyStagePlan
            t = self.db.execute(
                select(func.max(StrategyStagePlan.triggered_at))
                .where(StrategyStagePlan.strategy_instance_id == strategy.id, StrategyStagePlan.is_triggered.is_(True))
            ).scalar()
            if t is not None:
                cands.append(t)
        except Exception:  # noqa: BLE001
            pass
        try:
            t = self.db.execute(
                select(func.max(RiskEvent.created_at))
                .where(RiskEvent.strategy_instance_id == strategy.id,
                       RiskEvent.event_type.in_(self.RESIDUE_CLOCK_EVENTS))
            ).scalar()
            if t is not None:
                cands.append(t)
        except Exception:  # noqa: BLE001
            pass
        if not cands:
            return None
        from datetime import timezone as _tz
        cands = [c if c.tzinfo is not None else c.replace(tzinfo=_tz.utc) for c in cands]
        return max(cands)

    def _record_partial_trim(self, strategy, close_qty, keep_qty, why: str) -> None:
        """Fix 364c: 부분손절 **실행**을 사실대로 남긴다(잔량 시계 기준 + 감사). 실패해도 손절 흐름은 계속."""
        try:
            self.db.add(RiskEvent(
                strategy_instance_id=strategy.id,
                event_type="FORCE_SL_PARTIAL_TRIM",
                severity="WARNING",
                title=f"✂️ 부분 손절 — #{strategy.id} {strategy.symbol} {strategy.side}: {close_qty} 청산 / {keep_qty} 잔여",
                message=f"{why} (Fix 319/326 잔량 10 USDT 유지 · Fix 364c 잔량 시계 재기동)",
                event_payload={"close_qty": str(close_qty), "keep_qty": str(keep_qty),
                               "current_stage": strategy.current_stage,
                               "force_sl_roi_override": str(getattr(strategy, "force_sl_roi_override", None))},
            ))
            self.db.flush()
        except Exception as _e:  # noqa: BLE001
            logger.debug("[Fix364c] 부분손절 이벤트 기록 실패 (무시): %s", _e)

    def _residue_waited_hours(self, strategy) -> float | None:
        """Fix 363: 잔량이 다음 단계를 기다린 시간 = 첫 FORCE_SL_RESIDUE_KEPT 이벤트부터. 기록이 없으면 None."""
        try:
            from datetime import datetime, timezone
            from sqlalchemy import func, select
            # Fix 363b/364c: 시계는 **마지막 체결·추가·부분손절 이후**의 첫 RESIDUE_KEPT 부터 (func.max(StrategyStagePlan.triggered_at) 포함)
            since = self._residue_clock_anchor(strategy)
            q = (select(RiskEvent.created_at)
                 .where(RiskEvent.strategy_instance_id == strategy.id,
                        RiskEvent.event_type == "FORCE_SL_RESIDUE_KEPT"))
            if since is not None:
                q = q.where(RiskEvent.created_at > since)
            first = self.db.execute(q.order_by(RiskEvent.created_at.asc()).limit(1)).scalar()
            if first is None:
                return None
            if first.tzinfo is None:
                first = first.replace(tzinfo=timezone.utc)
            return (datetime.now(timezone.utc) - first).total_seconds() / 3600.0
        except Exception:  # noqa: BLE001
            return None

    def _record_residue_kept(self, strategy, why: str, next_why: str) -> None:
        """Fix 357: FORCE_SL_RESIDUE_KEPT 이벤트 — 같은 전략 60분에 1건, 실패해도 매매에 영향 없음."""
        try:
            from datetime import datetime, timedelta, timezone
            from sqlalchemy import select
            cutoff = datetime.now(timezone.utc) - timedelta(minutes=60)
            last = self.db.execute(
                select(RiskEvent.created_at)
                .where(RiskEvent.strategy_instance_id == strategy.id,
                       RiskEvent.event_type == "FORCE_SL_RESIDUE_KEPT")
                .order_by(RiskEvent.created_at.desc()).limit(1)
            ).scalar()
            if last is not None:
                if last.tzinfo is None:
                    last = last.replace(tzinfo=timezone.utc)
                if last >= cutoff:
                    return
            self.db.add(RiskEvent(
                strategy_instance_id=strategy.id,
                event_type="FORCE_SL_RESIDUE_KEPT",
                severity="INFO",
                title=f"⏸ 손절 판정 도달 — 잔량 유지 (다음 단계 대기) #{strategy.id} {strategy.symbol}",
                message=f"{why} | {next_why} (Fix 326 사장님 로직: 1단계 10 USDT 는 손절하지 않고 2단계를 기다린다)",
                event_payload={"why": str(why)[:300], "next_stage": str(next_why)[:300],
                               "current_stage": strategy.current_stage},
            ))
            self.db.commit()
        except Exception as _e357:  # noqa: BLE001
            logger.debug("[Fix357] 잔량 유지 이벤트 기록 실패 (무시): %s", _e357)
            try:
                self.db.rollback()
            except Exception:
                pass

    def _loss_ladder_disabled(self, strategy) -> tuple[bool, str]:
        """🧭 Fix 365: (True, why) 면 손실 구간 사다리·잔량 유지 없이 전량 청산 → 재진입 관리. 판정 실패 = 옛 동작."""
        try:
            from app.services.managed_symbols import loss_ladder_disabled
            return loss_ladder_disabled(self.db, strategy)
        except Exception as _e:  # noqa: BLE001
            logger.debug("[Fix365] 프로브 판정 실패 → 옛 동작: %s", _e)
            return False, ""

    def _record_probe_full_close(self, strategy, why: str) -> None:
        """🧭 Fix 365b: 프로브 전량 청산을 RiskEvent 로 남긴다 — managed_symbols 가 수동 정지와 구분해 「실패」로 센다."""
        try:
            self.db.add(RiskEvent(
                strategy_instance_id=strategy.id,
                event_type="FORCE_SL_FULL_CLOSE",
                severity="WARNING",
                title=f"🧭 프로브 전량 손절 — #{strategy.id} {strategy.symbol} {strategy.side}",
                message=f"{why} (Fix 365: 손실이면 청산 → 관리 명부 → 신호에 10 USDT 재진입)",
                event_payload={"current_stage": strategy.current_stage,
                               "force_sl_roi_override": str(getattr(strategy, "force_sl_roi_override", None))},
            ))
            self.db.flush()
        except Exception as _e:  # noqa: BLE001
            logger.debug("[Fix365] 마커 이벤트 기록 실패 (무시): %s", _e)

    def _has_next_stage(self, strategy) -> tuple[bool, str]:
        """다음 단계 계획이 남아 있는가.

        🩸 Fix 332 — Fix 326 이 만든 위험을 막는다.

        Fix 326 은 `ACTION_SKIP`(=이미 잔량 수준) 이면 손절하지 않고 잔량을
        유지한다. 사장님 사양「10 USDT 남기고 **다음 단계 진입**」의 앞부분이다.

        🚨 그런데 **다음 단계가 없으면** 그 잔량은 영원히 안 닫힌다.
           `stage_min_trim_ratio = 2` 때문에 보유 명목이 60 USDT 미만이면
           -5% 든 -400% 든 **전 구간 SKIP** 이다(감사에서 전 손실구간 재현 확인).
           즉 손절 주문이 **아예 나가지 않고** 증거금 전액을 거래소 강제청산까지
           끌고 간다. 실제로 #1988 TQQQUSDT(자본 10, 명목 20, 단계 1개)가
           36시간째 그 상태였다.

        → **다음 단계가 있으면 잔량 유지(사장님 루프 계속), 없으면 전량 청산(루프 종료).**
          이것이 사장님 사양을 지키면서 손절 공백을 없애는 유일한 경계다.

        ⚠️ fail-SAFE: 조회에 실패하면 **「다음 단계 없음」**으로 본다.
           판정 불가일 때 잔량을 방치하는 것보다 닫는 쪽이 안전하다
           (단계 진입 게이트의 fail 방향과 반대다 — 거기선 안 사면 그만이지만
            여기선 안 닫으면 손실이 커진다).
        """
        _probe365, _probe_why365 = self._loss_ladder_disabled(strategy)      # 🧭 Fix 365: 프로브 = 다음 단계 없음
        if _probe365:
            return False, _probe_why365
        try:
            from sqlalchemy import select
            from app.models.strategy_stage_plan import StrategyStagePlan
            cur = int(getattr(strategy, "current_stage", 1) or 1)
            row = self.db.execute(
                select(StrategyStagePlan)
                .where(StrategyStagePlan.strategy_instance_id == strategy.id)
                .where(StrategyStagePlan.stage_no > cur)
                .limit(1)
            ).scalar_one_or_none()
            if row is None:
                return False, f"다음 단계 계획 없음 (현재 {cur}단계가 마지막)"
            return True, f"{row.stage_no}단계 대기 중"
        except Exception as e:
            logger.warning(
                "[Fix332] #%s 다음 단계 조회 실패 → 「없음」으로 본다 (fail-SAFE): %s",
                getattr(strategy, "id", "?"), e,
            )
            return False, f"조회 실패 (fail-SAFE): {e}"

    def _execute_force_stop_loss(self, strategy) -> None:
        """손실 한도 강제 청산 실행 (FORCE_SL_LOSS_LIMIT_SPEC 2026-06-24).

        수동 stop_strategy 와 동일 종료 패턴: 미체결 주문 취소 + 전량 시장가 청산 + STOPPING.
        기존 _execute_stop_loss 와 핵심 차이: **재진입 X** (mark_reentry_ready 호출 안 함).
        = 사장님 손절 의사 = 그 전략 종료. 자동 재진입 시 사장님 의도 위반.
        """
        current_qty = abs(Decimal(str(strategy.current_position_qty)))

        # ═══════════════════════════════════════════════════════════════════
        # 🚨 Fix 319 (2026-09-03) — **여기가 사장님이 쓰는 손절이다.**
        #
        #   사장님 손절 설정(`force_sl_roi_override` = -5% / -10%)은
        #   `evaluate_force_stop_loss` → **이 함수**로 온다.
        #   Fix 318 은 `_execute_stop_loss`(-80~90% 일반 SL)에 붙어서
        #   **실제로는 아무 효과가 없었다.** #2046 AKEUSDT 가 전량 청산된 것도
        #   이 함수를 탔기 때문이다. 사전 검증을 하지 않아 함수를 잘못 골랐다.
        #
        #   사장님: "전략인스턴스에 선택한 옵션으로 **부분 손절**하고 다음 트리거
        #            단가에 포지션 진입" / "왜 이것도 10usdt 남기고 부분손절을
        #            해야 하는데 왜 이런거야"
        #
        #   → 손절 수량을 `compute_trim` 이 정한다.
        #     TRIM  : 10 USDT 만 남기고 청산 (사장님 사양) → **전략을 살려 둔다**
        #     SKIP  : **이미 잔량만 남았다 → 손절하지 않고 그대로 둔다** (Fix 326)
        #     BLOCK : 판정 불가 → 전량 청산 (안전측)
        #
        # ═══════════════════════════════════════════════════════════════════
        # 🚨 Fix 326 (2026-09-03) — 남긴 10 USDT 를 다음 사이클이 죽이고 있었다.
        #
        #   사장님: "10usdt는 남기는 부분 손절을 하라고 했잖아 **언제까지 이렇게 하나**"
        #
        #   실서버 로그가 정확히 보여줬다:
        #     07:55:00  MARSCOIN #2091 부분 손절 → 184 잔여 (명목 20.04)   ✅
        #     08:00:22  MARSCOIN #2091 「남길 것이 없다」 → **전량 청산**   ❌ 5분 뒤
        #     08:01:52  HEMI #2095 부분 손절 → 1173 잔여 (명목 20.01)      ✅
        #     08:02:09  HEMI #2095 「남길 만큼 크지 않다」 → **전량 청산**  ❌ 17초 뒤
        #
        #   남긴 잔량은 여전히 손절 ROI 아래라 **다음 사이클에 또 손절 대상**이 된다.
        #   그때 compute_trim 은 SKIP(=이미 잔량 수준)을 돌려주는데, 내가 그것을
        #   「전량 청산」으로 처리해 사장님 사양을 스스로 지웠다.
        #
        #   내가 근거로 적었던 "손절을 건너뛰면 손실이 무한정 커진다"는 **틀렸다.**
        #   잔량 증거금이 10 USDT 면 최대 손실도 10 USDT 다. 무한정 커지지 않는다.
        #   반대로 전량 청산하면 「다음 단계 트리거 대기」가 통째로 사라진다
        #   (화면에 「(미진입) 자본 1600 USDT」로 나온 것이 그 결과다).
        #
        #   🔁 교훈: **부분 청산을 만들면 「남긴 것」이 다음 사이클에 어떻게
        #      취급되는지 반드시 따라가라.** 한 번의 부분 손절은 성공해도
        #      다음 사이클이 그것을 지우면 사양은 구현되지 않은 것과 같다.
        # ═══════════════════════════════════════════════════════════════════
        _close_qty = current_qty
        _keep_qty = Decimal("0")
        if current_qty > 0:
            try:
                from app.services.stage_trim import (
                    ACTION_SKIP, ACTION_TRIM, compute_trim, trim_enabled,
                )
                # 🧭 Fix 365 (사장님 9/9 저녁): OBV 자동 인스턴스 + 프로브 모드 = 부분손절·잔량 유지 없이 **전량** → 재진입 관리
                _probe365, _probe_why365 = self._loss_ladder_disabled(strategy)
                if _probe365:
                    logger.warning("[Fix365] %s #%s 전량 손절 — %s", strategy.symbol, strategy.id, _probe_why365)
                    self._record_probe_full_close(strategy, _probe_why365)      # 명부가 「시스템 손절」로 세는 근거
                elif trim_enabled(self.db, strategy):
                    _mark = self.execution_service._fetch_current_mark_price(strategy.symbol)
                    _c, _k, _why, _act = compute_trim(
                        self.db, strategy.symbol, current_qty, _mark,
                        leverage=strategy.leverage,      # Fix 324
                    )
                    if _act == ACTION_TRIM and _c > 0 and _k > 0:
                        _close_qty, _keep_qty = _c, _k
                        # 🔁 Fix 338: 부분 손절 = 새 사이클 시작 → 피라미딩 카운터 리셋.
                        #   #2116: 손절 전 2회 소진 → 수동 재진입 뒤 추가 0회(max_pyramid_count).
                        try:
                            from app.workers.success_pyramiding_worker import reset_pyramid_count
                            if reset_pyramid_count(strategy.id):
                                logger.info("[Fix338] #%s 피라미딩 카운터 리셋 (부분손절 = 새 사이클)",
                                            strategy.id)
                        except Exception as _e338:
                            logger.debug("[Fix338] 카운터 리셋 실패 (무시): %s", _e338)
                        logger.warning(
                            "[Fix319] %s #%s **부분 손절**: %s 청산 / %s 잔여 — %s",
                            strategy.symbol, strategy.id, _c, _k, _why,
                        )
                        self._record_partial_trim(strategy, _c, _k, _why)      # Fix 364c
                    elif _act == ACTION_SKIP:
                        # 🚨 Fix 326: 이미 「10 USDT 잔량」 상태다.
                        #   여기서 전량 청산하면 사장님 사양이 사라진다.
                        # 🩸 Fix 332: 단, **다음 단계가 있을 때만** 유지한다.
                        #   없으면 그 잔량은 영원히 안 닫혀 손절이 사라진다.
                        _nx, _nxwhy = self._has_next_stage(strategy)
                        # 🎯 Fix 363: 잔량 대기가 상한(stage_residue_max_wait_hours, 기본 24h)을 넘으면 「다음 단계 없음」으로 보고
                        #   전량 손절 — 신호가 영영 안 오면 거래소 청산까지 방치되던 것(#4421 SOPH: 7시간 2단계 0회, 청산 경보 5회).
                        if _nx:
                            _waited363 = self._residue_waited_hours(strategy)
                            _max363 = self._residue_max_wait_hours()
                            if _waited363 is not None and _waited363 >= _max363:
                                logger.warning(
                                    "[Fix363] %s #%s 잔량 대기 %.1fh ≥ 상한 %.0fh → 전량 손절",
                                    strategy.symbol, strategy.id, _waited363, _max363,
                                )
                                _nx, _nxwhy = False, f"잔량 대기 {_waited363:.1f}h ≥ 상한 {_max363:.0f}h (Fix 363)"
                        if _nx:
                            logger.info(
                                "[Fix326] %s #%s 잔량 유지 — 손절하지 않음 (%s): %s | %s",
                                strategy.symbol, strategy.id, _act, _why, _nxwhy,
                            )
                            # 🧾 Fix 357: 「손절 판정은 떴는데 잔량 유지로 건너뜀」을 사실대로 남긴다 (시간당 1건).
                            #   옛날엔 이 경로가 아무 기록 없이 return 해서 FORCE_STOP_LOSS_TRIGGERED 만 남고
                            #   실행이 없는 것처럼 보였다(「손절 지연」 오독의 원인).
                            self._record_residue_kept(strategy, _why, _nxwhy)
                            return
                        logger.warning(
                            "[Fix332] %s #%s **전량 손절** — 잔량이지만 %s "
                            "(유지하면 손절이 영영 안 나간다): %s",
                            strategy.symbol, strategy.id, _nxwhy, _why,
                        )
                    else:
                        logger.info("[Fix319] %s #%s 전량 손절 (%s): %s",
                                    strategy.symbol, strategy.id, _act, _why)
            except Exception as _fe:
                logger.warning("[Fix319] %s 부분 손절 판정 실패 → 전량: %s",
                               strategy.symbol, _fe)

        # 1) 미체결 LIMIT 취소 — 🚨 **부분 손절이면 취소하지 않는다.**
        #    다음 단계 트리거 LIMIT 이 지워지면 사장님 사다리가 사라진다.
        if _keep_qty <= 0:
            try:
                self.execution_service.client.cancel_all_orders(symbol=strategy.symbol)
            except Exception as _e:
                logger.warning("[force-sl] cancel_all_orders 실패 strategy=%s: %s", strategy.id, _e)

        # 2) 시장가 청산 (전량 또는 잔량 남기고).
        if current_qty > 0:
            try:
                self.execution_service.emergency_close_position(
                    strategy.id, quantity=_close_qty,
                    for_stage_transition=bool(_keep_qty > 0),
                )
            except EmergencyCloseInProgress:
                return  # 다른 caller 가 청산 중 — 다음 cycle 재시도
            except ValueError:
                # 거래소 포지션 0 — emergency_close 가 이미 미체결 취소 + STOPPED 마킹함.
                pass

        # 🚨 부분 손절이면 전략을 **종료하지 않는다.**
        #    STOPPING 을 찍으면 stream_service 가 STOPPED(터미널)로 확정해
        #    잔량도 「남겨두기」도 다음 단계 진입도 전부 깨진다.
        if _keep_qty > 0:
            logger.info(
                "[Fix319] %s #%s 잔량 %s 유지 — 전략 종료하지 않음 (다음 단계 트리거 대기)",
                strategy.symbol, strategy.id, _keep_qty,
            )
            self.db.commit()
            return

        # 3) 종료 마킹 (STOPPING → reconcile 가 flat 확인 시 STOPPED). 재진입 X.
        strategy.status = "STOPPING"
        self.db.commit()

        # 손실률(%) — 사용자 마진 대비 leveraged ROI (기존 SL 알림과 동일 계산).
        loss_amount = Decimal(str(strategy.realized_pnl or 0)) + Decimal(str(strategy.unrealized_pnl or 0))
        pnl_pct = None
        try:
            capital = Decimal(str(strategy.total_capital or 0))
            leverage = Decimal(str(strategy.leverage)) if strategy.leverage else LEVERAGE_FALLBACK
            if capital > 0:
                pnl_pct = (loss_amount * leverage / capital * PERCENT_DENOMINATOR).quantize(USDT_PRICE_PRECISION)
        except Exception as _e:
            logger.warning("[force-sl] pnl_pct 계산 실패 strategy=%s: %s", strategy.id, _e)

        self.notification_service.send_stop_loss_alert(
            strategy_instance_id=strategy.id, symbol=strategy.symbol, side=strategy.side,
            total_capital=str(strategy.total_capital),
            current_loss_amount=str(loss_amount.quantize(USDT_PRICE_PRECISION)),
            pnl_pct=pnl_pct,
        )
        # 🚫 mark_reentry_ready 호출 안 함 = 재진입 X (= 사장님 손절 의사 존중).

    def _execute_stop_loss(self, strategy) -> None:
        # SHORT 포지션은 음수 qty 로 저장됨 — abs() 로 양수화 후 청산.
        # 이전엔 `current_qty > 0` 이라 SHORT SL 이 실행되지 않는 버그가 있었음.
        current_qty = abs(Decimal(str(strategy.current_position_qty)))

        # ═══════════════════════════════════════════════════════════════════
        # 🚨 Fix 318 (2026-09-03 사장님): **손절도 「부분 손절」이다.**
        #
        #   사장님 원문:
        #     "전략인스턴스에 선택한 옵션으로 **부분 손절**하고 다음 트리거 단가에
        #      포지션 진입하고 또 손실이면 **부분청산**하고 다음단계 트리거 단가에"
        #     "왜 이것도 10usdt 남기고 부분손절을 해야 하는데 왜 이런거야"
        #
        #   Fix 304 는 「단계 진입 **직전** 정리」에만 붙어 있었다. 그래서 손절선에
        #   먼저 닿으면 여기서 **전량 청산**이 나가고 전략이 종료됐다
        #   (실제 사고: #2046 AKEUSDT — 사장님이 화면에서 「종료 중」을 보셨다).
        #   손절이 전량이면 잔량이 안 남아 「전략 인스턴스에 남겨두기」도,
        #   「다음 단계 트리거 진입」도 성립하지 않는다.
        #
        #   → 손절 수량 자체를 `compute_trim` 으로 정한다.
        #     TRIM  : 10 USDT 만 남기고 청산 (사장님 사양)
        #     SKIP  : **이미 잔량만 남았다 → 손절하지 않고 그대로 둔다** (Fix 326)
        #     BLOCK : 판정 불가 → **전량 청산** (안전측)
        #
        #   🚨 Fix 326 정정: 원래 여기 "SKIP → 전량 청산 (손절을 건너뛰면 손실이
        #      무한정 커진다)" 이라고 적혀 있었다. **틀렸다.** 잔량 증거금이
        #      10 USDT 면 최대 손실도 10 USDT 다. 전량 청산하면 사장님 사양
        #      (10 남기고 다음 단계 대기)이 다음 사이클에 지워진다.
        #      force SL 쪽 Fix 326 주석에 실서버 로그 근거가 있다.
        #
        #   🚨 단계 진입(Fix 316)과 BLOCK 의 fail 방향은 여전히 **반대**다.
        #      거기서는 판정 불가면 진입을 막지만(안 사면 그만), 손절은
        #      판정 불가일 때 막으면 손실이 커진다.
        # ═══════════════════════════════════════════════════════════════════
        _close_qty = current_qty
        _keep_qty = Decimal("0")
        if current_qty > 0:
            try:
                from app.services.stage_trim import (
                    ACTION_SKIP, ACTION_TRIM, compute_trim, trim_enabled,
                )
                _probe365, _probe_why365 = self._loss_ladder_disabled(strategy)      # 🧭 Fix 365
                if _probe365:
                    logger.warning("[Fix365] %s #%s 전량 손절 — %s", strategy.symbol, strategy.id, _probe_why365)
                    self._record_probe_full_close(strategy, _probe_why365)      # 명부가 「시스템 손절」로 세는 근거
                elif trim_enabled(self.db, strategy):
                    _mark = self.execution_service._fetch_current_mark_price(strategy.symbol)
                    _c, _k, _why, _act = compute_trim(
                        self.db, strategy.symbol, current_qty, _mark,
                        leverage=strategy.leverage,      # Fix 324
                    )
                    if _act == ACTION_TRIM and _c > 0:
                        _close_qty, _keep_qty = _c, _k
                        # 🔁 Fix 338: 부분 손절 = 새 사이클 시작 → 피라미딩 카운터 리셋 (force SL 과 동일)
                        try:
                            from app.workers.success_pyramiding_worker import reset_pyramid_count
                            if reset_pyramid_count(strategy.id):
                                logger.info("[Fix338] #%s 피라미딩 카운터 리셋 (부분손절 = 새 사이클)",
                                            strategy.id)
                        except Exception as _e338:
                            logger.debug("[Fix338] 카운터 리셋 실패 (무시): %s", _e338)
                        logger.warning(
                            "[Fix318] %s #%s 부분 손절: %s 청산 / %s 잔여 — %s",
                            strategy.symbol, strategy.id, _c, _k, _why,
                        )
                        self._record_partial_trim(strategy, _c, _k, _why)      # Fix 364c
                    elif _act == ACTION_SKIP:
                        # 🚨 Fix 326: 이미 잔량 수준 → 손절하지 않고 그대로 둔다.
                        # 🩸 Fix 332: 단, 다음 단계가 있을 때만 (없으면 영구 방치가 된다).
                        _nx2, _nxwhy2 = self._has_next_stage(strategy)
                        if _nx2:
                            logger.info(
                                "[Fix326] %s #%s 잔량 유지 — 손절하지 않음 (%s): %s | %s",
                                strategy.symbol, strategy.id, _act, _why, _nxwhy2,
                            )
                            return
                        logger.warning(
                            "[Fix332] %s #%s **전량 손절** — 잔량이지만 %s: %s",
                            strategy.symbol, strategy.id, _nxwhy2, _why,
                        )
                    else:
                        logger.info(
                            "[Fix318] %s #%s 전량 손절 (%s): %s",
                            strategy.symbol, strategy.id, _act, _why,
                        )
            except Exception as _fe:
                logger.warning(
                    "[Fix318] %s 부분 손절 판정 실패 → 전량 청산: %s",
                    strategy.symbol, _fe,
                )

            try:
                self.execution_service.emergency_close_position(
                    strategy.id, quantity=_close_qty,
                    for_stage_transition=bool(_keep_qty > 0),   # 잔량 유지 = 전략 살림
                )
            except EmergencyCloseInProgress:
                return  # #120 fix: 다른 caller 가 청산 중 — 다음 cycle 재시도

        # 🚨 잔량을 남긴 부분 손절이면 전략을 종료시키지 않는다.
        #    STOPPING 을 찍으면 stream_service 가 STOPPED(터미널)로 확정해
        #    「전략 인스턴스에 남겨두기」와 다음 단계 진입이 모두 깨진다.
        if _keep_qty > 0:
            logger.info(
                "[Fix318] %s #%s 잔량 %s 유지 — 전략 종료하지 않음 (다음 단계 대기)",
                strategy.symbol, strategy.id, _keep_qty,
            )
            self.db.commit()
            return

        strategy.status = "STOPPING"
        self.db.commit()

        # 손실률(%) 계산 — 사용자 마진 대비 leveraged ROI
        # margin = capital / leverage → ROI = USD 손실 × leverage / capital × 100
        loss_amount = Decimal(str(strategy.realized_pnl)) + Decimal(str(strategy.unrealized_pnl))
        pnl_pct = None
        try:
            capital = Decimal(str(strategy.total_capital))
            leverage = Decimal(str(strategy.leverage)) if strategy.leverage else LEVERAGE_FALLBACK
            if capital > 0:
                pnl_pct = (loss_amount * leverage / capital * PERCENT_DENOMINATOR).quantize(USDT_PRICE_PRECISION)
        except Exception as _e:
            logger.warning("[#13] SL pnl_pct 계산 실패 strategy=%s: %s", strategy.id, _e)

        self.notification_service.send_stop_loss_alert(
            strategy_instance_id=strategy.id, symbol=strategy.symbol, side=strategy.side,
            total_capital=str(strategy.total_capital),
            current_loss_amount=str(loss_amount.quantize(USDT_PRICE_PRECISION)),
            pnl_pct=pnl_pct,
        )
        self.risk_service.mark_reentry_ready(strategy.id)

    # ──────────────── 크라이시스 복구 모드 액션 (Phase D-2) — 🚨 DEAD CODE ────────────────
    def _execute_crisis_action(self, strategy, action: str) -> None:
        """🚨 DEAD CODE (2026-06-03 #12 분석 확인) — 호출처 없음 + Stage 2 보호 미연결.

        호출처 검색: `grep _execute_crisis_action backend/app/` → 0건 (정의만 있음).

        원래 의도 (Phase D-2 미완성):
          - CRISIS_TP1:        TP1 발동 후 25% 청산 + Stage 2 진입 (status=CRISIS_TP1_DONE)
          - CRISIS_TRAIL_FULL: 피크 대비 트레일링 -5% 회귀 → 전량 청산
          - CRISIS_HARD_SL:    피크 대비 -1% 회귀 → 전량 빠른 손절

        미연결 이유:
          - risk_service.evaluate_take_profit_level 가 'CRISIS_TRAIL_FULL'/'CRISIS_HARD_SL' 반환 X
          - 크라이시스 모드 시 정상 TP 흐름 (_execute_take_profit) 이 TP override 만 처리 (5/10/15/20%)
          - Stage 2 보호 정책 자체가 미구현

        사장님 결정 (2026-05-14): 크라이시스 비활성 (-100 sentinel)
          → 신규 strategy 는 크라이시스 진입 X → 이 함수 wire-up 필요성 매우 낮음

        미래 wire-up 시 참고 (원본 코드 = git history 에 보존):
          1. risk_service.evaluate_take_profit_level 가 Stage 2 보호 액션 반환하도록 추가
          2. process_action 에서 이 함수 호출
          3. 또는 별도 worker (crisis_stage2_protection_monitor) 신설

        안전 가드: 호출 시 NotImplementedError raise (silent 실행 차단).
        """
        raise NotImplementedError(
            f"_execute_crisis_action({action!r}) DEAD CODE — Stage 2 보호 미구현. "
            "docstring 참고 후 wire-up 또는 함수 영구 제거."
        )
