import logging
from datetime import datetime, timezone
from decimal import Decimal

from app.core.redis_client import get_redis_client

logger = logging.getLogger(__name__)
from app.core.strategy_status import TOTAL_TP_LEVELS   # Fix 186: TP 단계 수 단일 진실
from app.models.risk_event import RiskEvent
from app.observability.metrics import strategy_stop_loss_total
from app.repositories.position_repository import PositionRepository
from app.repositories.strategy_repository import StrategyRepository
from app.services import sl_margin_follow as _SMF   # 🛡 Fix 486 증거금 추가 → 손절선 추종
from app.services.strategy_calculator import StrategyCalculator, SymbolRule

# 트레일링 익절 / 크라이시스 / 손실 알림 정책 상수 — 2026-05-14 Phase 2 centralize.
# 정책 변경 시 app/core/risk_constants.py 만 수정 → 모든 사용처 자동 반영.
# 이 모듈은 backward compat 을 위해 재export (외부 import 경로 유지).
#
# 정책 history (참조):
# - 트레일링 v5 (2026-05-12): TP3+ AND stage>=3 두 조건 동시 만족
# - 크라이시스 v2 (2026-05-07): -50% 손실 + 모든 단계 진입 후 +5% 부터 회복
# - 5-14: template.crisis_max_loss_threshold 사용자 정의 가능 (-100=비활성)
from app.core.risk_constants import (
    CRISIS_HARD_SL_THRESHOLD_PCT as CRISIS_HARD_SL_THRESHOLD,
    CRISIS_MAX_LOSS_THRESHOLD_DEFAULT as CRISIS_MAX_LOSS_THRESHOLD,
    CRISIS_TP1_THRESHOLD_PCT as CRISIS_TP1_THRESHOLD,
    CRISIS_TRAILING_DROP_PCT as CRISIS_TRAILING_DROP,
    LOSS_ALERT_THRESHOLD_PCT as LOSS_ALERT_THRESHOLD,
    PEAK_REDIS_TTL_SECONDS,
    TRAILING_MIN_STAGE,
    TRAILING_MIN_TP_INDEX,
    TRAILING_PEAK_THRESHOLD_PCT as TRAILING_TP_PEAK_THRESHOLD,
    TRAILING_RETRACE_PCT as TRAILING_TP_RETRACE_AMOUNT,
)

def force_sl_should_trigger(
    *,
    side: str,
    avg_entry: Decimal | float | str | None,
    mark_price: Decimal | float | str | None,
    leverage: Decimal | float | str | None,
    enabled: bool,
    threshold: Decimal | float | str | None,
) -> bool:
    """손실 한도 강제 청산 ROI 판정 (순수 함수 — DB 무관, 테스트 가능).

    FORCE_SL_LOSS_LIMIT_SPEC 2026-06-24. 기존 SL 과 ROI 계산 동일:
      LONG:  (mark - avg) / avg × 100 × lev
      SHORT: (avg - mark) / avg × 100 × lev
    `enabled` False 거나 threshold<=0 거나 가격 없음 → False (= 청산 금지, 안전 최우선).
    threshold 는 양수 (예: 10). ROI <= -threshold 이면 True.
    """
    from app.core.risk_constants import LEVERAGE_FALLBACK, PERCENT_DENOMINATOR
    if not enabled:
        return False
    if threshold is None:
        return False
    thr = Decimal(str(threshold))
    if thr <= 0:
        return False
    if avg_entry is None or mark_price is None:
        return False
    avg = Decimal(str(avg_entry))
    mark = Decimal(str(mark_price))
    if avg <= 0 or mark <= 0:
        return False
    lev = Decimal(str(leverage)) if leverage else LEVERAGE_FALLBACK
    if (side or "").upper() == "LONG":
        price_change_pct = ((mark - avg) / avg) * PERCENT_DENOMINATOR
    else:  # SHORT
        price_change_pct = ((avg - mark) / avg) * PERCENT_DENOMINATOR
    roi = price_change_pct * lev
    return roi <= -thr


def resolve_force_sl(
    *,
    override_enabled: bool | None,
    override_roi: Decimal | float | str | None,
    global_enabled: bool,
    global_roi: Decimal,
) -> tuple[bool, Decimal]:
    """전략별 override → 전역 우선순위 해석 (순수 함수, 테스트 가능).

    사장님 2026-06-24: "모두에게 같은 적용 + 각 전략에 우선하는 방식".
    override 값이 None 이면 전역 상속, 아니면 전략 우선.
    """
    enabled = override_enabled if override_enabled is not None else global_enabled
    threshold = Decimal(str(override_roi)) if override_roi is not None else global_roi
    return enabled, threshold


LIQ_GUARD_SIGNALS = frozenset({"pumpflipi4", "pumpflip"})   # 🎯 Fix 544: 강제청산가 바로 앞에서 먼저 닫는 가족 (다른 가족은 무변경)
FORCE_SL_EVENT_DEDUP_MINUTES = 60      # Fix 357: 같은 전략의 FORCE_STOP_LOSS_TRIGGERED 는 60분에 1건 (Claude 가 정함)


def force_sl_event_recently_recorded(db, strategy_id: int, minutes: int = FORCE_SL_EVENT_DEDUP_MINUTES) -> bool:
    """이 전략의 FORCE_STOP_LOSS_TRIGGERED 가 최근 `minutes` 분 안에 이미 기록됐는가 (Fix 357 중복 억제).
    조회 실패는 False(= 기록한다) — 기록이 빠지는 쪽보다 한 줄 더 남는 쪽이 안전하다."""
    try:
        from datetime import timedelta
        from sqlalchemy import select
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=minutes)
        last = db.execute(
            select(RiskEvent.created_at)
            .where(RiskEvent.strategy_instance_id == strategy_id,
                   RiskEvent.event_type == "FORCE_STOP_LOSS_TRIGGERED")
            .order_by(RiskEvent.created_at.desc())
            .limit(1)
        ).scalar()
        if last is None:
            return False
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        return last >= cutoff
    except Exception as e:  # noqa: BLE001
        logger.debug("[Fix357] 중복 조회 실패 (기록함): %s", e)
        return False


class RiskService:
    def __init__(self, db) -> None:
        self.db = db
        self.strategy_repo = StrategyRepository(db)
        self.position_repo = PositionRepository(db)

    def _get_total_stages(self, strategy) -> int:
        """Strategy 의 template stages_config 에서 총 단계 수 조회.

        1~10 단계 동적 지원. 비어있는 단계는 capitals 에 없으므로 자동 제외됨.
        Template 가 없거나 stages_config 가 없으면 legacy 4단계로 fallback.
        """
        from app.models.strategy_template import StrategyTemplate
        tpl = self.db.get(StrategyTemplate, strategy.strategy_template_id)
        if not tpl:
            return 4
        cfg = tpl.stages_config or {}
        capitals = cfg.get("capitals") or []
        return len(capitals) if capitals else 4

    def _roi_if_next_stage_reached(self, strategy, side, avg_entry, leverage):
        """다음 **미발동** 단계에 가격이 도달했을 때의 ROI. 계획이 없으면 None.

        🚨 Fix 235 (2026-08-31) — v130 게이트의 교착 안전판.

        v130 게이트는 「다음 단계가 남아 있으면 강제 손절을 보류한다」이다.
        의도는 「물타기 기회를 남긴다」인데, 그 단계가 **도달 불가능한 자리**에
        깔려 있으면 이렇게 굳는다:

            손절  ->  단계가 남아서 잠김
            단계  ->  도달 불가로 영원히 안 열림
                 =>  손절이 영원히 안 걸린다 = 청산까지 보유

        실측 #1873 SKRUSDT SHORT: force_sl 5% 인데 미실현 -746.
        평단 0.01981778 인데 2단계 트리거가 0.2525 = 평단의 **12.7배**.
        숏이라 그 가격까지 **올라가야** 2단계가 열리므로 살아서 도달할 수 없다.
        #1488 이 -6,981 까지 갔던 구조와 같다.

        판정은 **임의 상수가 아니라 산술**로 한다 — 그 단계에 도달했을 때의
        ROI 가 -100% 를 넘으면 증거금이 이미 전부 없어졌다는 뜻이라
        **그 전에 거래소 청산이 먼저 온다**. 즉 그 단계는 증명 가능하게
        도달 불가다. 정상적인 물타기 단계(ROI -20%, -50% 등)는 영향받지 않으므로
        살아 있는 다른 전략의 손절 동작은 바뀌지 않는다.
        """
        if avg_entry is None or avg_entry <= 0:
            return None
        try:
            from app.models.strategy_stage_plan import StrategyStagePlan as _SP

            plan = (
                self.db.query(_SP)
                .filter(
                    _SP.strategy_instance_id == strategy.id,
                    _SP.is_triggered.is_(False),
                    _SP.trigger_price.isnot(None),
                )
                .order_by(_SP.stage_no)
                .first()
            )
            if plan is None:
                return None
            trg = Decimal(str(plan.trigger_price))
            lev = Decimal(str(leverage or 1))
            if side == "LONG":
                move = (trg - avg_entry) / avg_entry
            else:
                move = (avg_entry - trg) / avg_entry
            return move * Decimal("100") * lev
        except Exception:  # noqa: BLE001 - 판정 실패는 옛 동작(보류)으로 떨어뜨린다
            logger.exception("[Fix235] 다음 단계 ROI 산출 실패 — 게이트는 옛 동작 유지")
            return None

    # ══════════════════════════════════════════════════════════════════════
    # 🛡 Fix 486 (2026-11-11) — 증거금을 넣으면 손절선도 따라 내려가게
    #   사장님: "증거금을 넣으면 손절선도 따라 내려가게" · "운영중인 인스턴스도 모두 같이 적용되게 해줘"
    #   판정은 순수 함수(sl_margin_follow.py). 여기서는 입력만 모은다:
    #     · A = DB 에 기록된 증거금 추가 합 (RiskEvent ADD_MARGIN_SUCCESS payload.amount)
    #     · 최신 포지션 스냅샷(격리증거금·미실현손익·청산가·수량·평단·시각)
    #   어떤 실패든 「미적용」(옛 판정)으로 돌아간다 — 손절을 느슨하게 만드는 쪽으로 실패하지 않는다.
    # ══════════════════════════════════════════════════════════════════════
    def _margin_added_hold(self, strategy, kind: str, roi) -> bool:
        """🛑 Fix 492 (2026-11-21 사장님 「증거금을 추가해서 모두 바이낸스 강제청산전까지 우리 시스템에서는
        모든 인스턴스에서 청산은 없어」): 사람이 증거금을 추가한 인스턴스는 손절·강제손절·청산 가드를 걸지 않는다.

        사고: #4568 SNXXUSDT — IP 차단으로 포지션 스냅샷이 5분 넘게 낡자 Fix 486 이 옛 손절선(−100%)으로
        돌아가 ROI −130% 에서 손절 발동 → 시장가 매도가 차단 때문에 6분마다 실패하며 반복(차단 풀리면 체결될 뻔).
        증거금 추가 기록(RiskEvent ADD_MARGIN_SUCCESS)이 하나라도 있으면 True(= 청산 안 함). 읽기 실패는 False(옛 동작)."""
        try:
            added = self._added_margin_recorded(strategy.id)
        except Exception as e:  # noqa: BLE001
            logger.warning("[Fix492] #%s 증거금 추가 기록 읽기 실패 → 옛 판정: %s", getattr(strategy, "id", "?"), e)
            return False
        if added > 0:
            logger.warning("[Fix492] #%s %s %s 조건(ROI %.2f%%)이지만 증거금 추가 %s USDT 인스턴스 = 우리 시스템 청산 없음",
                           strategy.id, strategy.symbol, kind, roi, added)
            return True
        return False

    def _added_margin_recorded(self, strategy_id: int) -> Decimal:
        """이 전략에 사람이 넣은 증거금 합(USDT). 기록이 없거나 읽기 실패면 0."""
        from sqlalchemy import select
        total = Decimal("0")
        rows = self.db.execute(
            select(RiskEvent.event_payload).where(
                RiskEvent.strategy_instance_id == strategy_id,
                RiskEvent.event_type == "ADD_MARGIN_SUCCESS",
            )
        ).all()
        for (payload,) in rows:
            try:
                amt = Decimal(str((payload or {}).get("amount")))
            except Exception:  # noqa: BLE001 — 깨진 한 줄 때문에 전체를 버리지 않는다
                continue
            if amt.is_finite() and amt > 0:
                total += amt
        return total

    def _liq_guard(self, strategy, side, avg_entry, mark_price) -> bool:
        """🎯 Fix 544: 손절이 멀게(가격 40%) 설계된 가족만 — 거래소 강제청산가 바로 앞(기본 3%)이면 손절선 전이라도 먼저 닫는다.
        (Fix 546 부터 이 가족은 1배 = 손절 60% 또는 +90% · 청산 거리 약 +90~98%, 같은 규칙)
        2배 SHORT 의 강제청산 거리는 종목 유지증거금률에 따라 +42.8~48.5% 이고, 음수 펀딩비가 증거금을 깎으면 더 가까워진다
        (운영 실측 IOTXUSDT +47.8% → +35.6%). 청산가가 없거나 평단 +10% 안쪽(옛 값·깨진 값)이면 판정하지 않는다 = 손절 40% 그대로."""
        if str(getattr(strategy, "entry_signal", "") or "") not in LIQ_GUARD_SIGNALS or side != "SHORT":
            return False
        try:
            liq = Decimal(str(getattr(strategy, "liquidation_price", None) or 0))
            if not liq.is_finite() or liq < avg_entry * Decimal("1.10"):
                return False
            from app.services.system_settings_service import SystemSettingsService
            buf = min(max(SystemSettingsService(self.db).get_decimal(_SMF.S_LIQ_BUFFER, _SMF.DEFAULT_LIQ_BUFFER_PCT), Decimal("0.5")), Decimal("20"))
            hit = mark_price >= liq * (Decimal("100") - buf) / Decimal("100") and mark_price > avg_entry
            if hit:
                logger.warning("[Fix544] #%s %s 강제청산가 %s 의 %s%% 앞 → 손절선 전에 먼저 닫음 (현재가 %s)",
                               strategy.id, strategy.symbol, liq, buf, mark_price)
            return hit
        except Exception as e:  # noqa: BLE001 — 실패 = 원래 손절선 그대로
            logger.warning("[Fix544] #%s 강제청산 앞 판정 실패 → 손절선만: %s", getattr(strategy, "id", "?"), type(e).__name__)
            return False

    def _margin_follow(self, strategy, sl_pct, leverage, avg_entry, mark_price, latest_position=None):
        """증거금 추가를 반영한 유효 손절% (FollowResult). 실패 = 미적용."""
        _base = Decimal(str(sl_pct))
        try:
            from app.services.system_settings_service import SystemSettingsService
            ss = SystemSettingsService(self.db)
            if not ss.get_bool(_SMF.S_ENABLED, _SMF.DEFAULT_ENABLED):
                return _SMF.FollowResult(False, _base, False, Decimal("0"), "꺼짐")
            added = self._added_margin_recorded(strategy.id)
            if added <= 0:
                return _SMF.FollowResult(False, _base, False, Decimal("0"), "증거금 추가 기록 없음")
            # 설정값은 안전 범위로 자른다 (버퍼 0 이면 거래소 청산이 먼저 올 수 있다)
            buf = min(max(ss.get_decimal(_SMF.S_LIQ_BUFFER, _SMF.DEFAULT_LIQ_BUFFER_PCT), Decimal("0.5")), Decimal("20"))
            age_max = int(min(max(ss.get_decimal(_SMF.S_MAX_AGE, Decimal(_SMF.DEFAULT_MAX_AGE_SEC)), Decimal("30")), Decimal("900")))
            min_extra = min(max(ss.get_decimal(_SMF.S_MIN_EXTRA, _SMF.DEFAULT_MIN_EXTRA_PCT), Decimal("0")), Decimal("50"))
            # 스냅샷은 positionRisk 동기화 것만 쓴다. 사용자 스트림(ACCOUNT_UPDATE) 스냅샷은 isolated_margin 칸이
            #   「격리지갑(iw)」이라 뜻이 다르고(W 가 손실만큼 부풀어 보인다) 청산가도 전략의 옛 값이다.
            from sqlalchemy import select as _select
            from app.models.position import Position as _Position
            pos = self.db.execute(
                _select(_Position)
                .where(_Position.strategy_instance_id == strategy.id, _Position.source == _SMF.SNAPSHOT_SOURCE)
                .order_by(_Position.snapshot_time.desc(), _Position.id.desc())
                .limit(1)
            ).scalars().first()
            age = None
            snap_time = getattr(pos, "snapshot_time", None)
            if snap_time is not None:
                if snap_time.tzinfo is None:
                    snap_time = snap_time.replace(tzinfo=timezone.utc)
                age = (datetime.now(timezone.utc) - snap_time).total_seconds()
            res = _SMF.follow(
                side=strategy.side, sl_pct=_base, leverage=leverage,
                qty=strategy.current_position_qty, avg_entry=avg_entry, mark_price=mark_price,
                added_margin_recorded=added,
                snap_qty=getattr(pos, "position_amt", None),
                snap_entry_price=getattr(pos, "entry_price", None),
                snap_isolated_margin=getattr(pos, "isolated_margin", None),
                snap_unrealized_pnl=getattr(pos, "unrealized_pnl", None),
                snap_liq_price=getattr(pos, "liquidation_price", None),
                snap_margin_type=getattr(pos, "margin_type", None),
                snapshot_age_sec=age,
                params=_SMF.FollowParams(True, buf, age_max, min_extra),
                snap_side=getattr(pos, "position_side", None) or getattr(pos, "side", None),
            )
            logger.info("[Fix486] #%s %s 증거금 추종: %s", strategy.id, strategy.symbol, res.reason)
            return res
        except Exception as e:  # noqa: BLE001
            logger.warning("[Fix486] #%s 증거금 추종 계산 실패 → 옛 판정: %s", getattr(strategy, "id", "?"), e)
            return _SMF.FollowResult(False, _base, False, Decimal("0"), f"계산 실패 — 옛 판정 ({type(e).__name__})")

    def _stage_gate_exempt(self, strategy) -> tuple[bool, str]:
        """단계 게이트(「단계가 남으면 손절 보류」)를 **면제**받는가.

        🚨 Fix 321 (2026-09-03): 이 판정이 **세 곳에 흩어져** 있었고 면제는
           force SL 한 곳에만 있었다. 그래서 Fix 315 가 신규 전략을 3단계로
           바꾸자 일반 SL 이 그대로 잠겼다. 한 곳으로 모아 **세 게이트가 같은
           판정을 쓰게** 한다 — 한쪽만 고치는 사고를 구조적으로 막는다.

        면제 대상(전부 「단계마다 손절해야 하는」 설계):
          · 청산 후 재진입 (v131)
          · 분할매수 split_entry (Fix 178) — 1·2·3차 어느 시점이든 -5%
          · 단계 사다리 stage_ladder (Fix 315)
          · 단계 정리 Fix 304 ON (Fix 317) — 「단계마다 청산하고 다음 단계」

        면제가 아니면 옛 물타기 동작(v130) 그대로 — 남의 전략을 바꾸지 않는다.

        ## 🚨 왜 이 면제가 필요한가 (Fix 317 실측, 2026-09-03)

        사장님: "일단 급한건 기본 방식이야 이건 확실하게 해줘야해
                 그래야 지금까지 잃은걸 다시 벌수 있어"

        단계 계획이 있는 전략 **1,221건 중 371건(30%)** 이 이 게이트에 걸려
        **손절이 마지막 단계까지 보류**되고 있었다:

            #2046 AKEUSDT     수동 3단계 / force_sl **-3%** / stage 1 → 보류
            #2047 MUBARAKUSDT 수동 3단계 / force_sl **-5%** / stage 1 → 보류

        즉 사장님이 -3% 로 설정해도 3단계를 다 채우기 전엔 손절이 안 열린다.
        그 사이 손실은 무한정 커진다 (#2032 가 -96.74% 표시까지 간 구조).

        게이트의 전제는 「단계가 남으면 추가 진입해서 평단 평균화」= **물타기**인데,
        사장님 사양은 **단계마다 손절**이라 정면 충돌한다.
        """
        if bool(getattr(strategy, "retry_after_liquidation_enabled", False)):
            return True, "청산 후 재진입"
        _mode = str(getattr(strategy, "capital_management_mode", "") or "").lower()
        if _mode == "split_entry":
            return True, "분할매수(split_entry)"
        try:
            from app.services.sajangnim_capital import is_stage_ladder
            if is_stage_ladder(strategy):
                return True, "단계 사다리(stage_ladder)"
        except Exception as e:      # 판정 실패 = 옛 동작 (fail-safe)
            logger.warning("[Fix321] 사다리 판정 실패 → 옛 동작: %s", e)
        try:
            from app.services.stage_trim import trim_enabled
            if trim_enabled(self.db, strategy):
                return True, "단계 정리(Fix304)"
        except Exception as e:
            logger.warning("[Fix321] trim 판정 실패 → 옛 동작: %s", e)

        # ═══════════════════════════════════════════════════════════════
        # 🚨 Fix 322 (2026-09-03) — **사장님이 손절 %를 정했으면 그 %에서 손절한다.**
        #
        #   사장님: "철저하게 기본 방식과 OBV 자동은 문제없게 해줘야해"
        #
        #   Fix 321 까지의 면제 4종은 전부 **모드 마커**에 의존했다. 그런데
        #   사장님이 화면에서 만드는 **기본 방식**은 `capital_management_mode`
        #   가 항상 `"fixed"` 이고(`cm-submit.js`), 재진입 체크도 안 하므로
        #   **`stage_trim_before_next_enabled` 하나에만 매달려 있었다.**
        #   → 사장님이 그 스위치를 끄는 순간 **손절이 다시 마지막 단계까지 잠긴다.**
        #   (실측 371건/1,221건이 그 상태였다)
        #
        #   손절 발동 여부가 「단계 정리를 켰는가」에 좌우되는 것은 뒤집힌 구조다.
        #   **사장님이 그 전략에 손절 ROI 를 명시했다면 그것이 곧 의사표시**이므로
        #   단계 게이트를 면제한다. v130 의 「물타기 기회」는 손절을 명시하지 않은
        #   전략에만 남는다.
        # ═══════════════════════════════════════════════════════════════
        try:
            _fs_on = getattr(strategy, "force_sl_enabled_override", None)
            _fs_roi = getattr(strategy, "force_sl_roi_override", None)
            if _fs_on is True or (_fs_roi is not None and Decimal(str(_fs_roi)) > 0):
                return True, f"손절 명시(ROI -{_fs_roi}%)"
        except Exception as e:
            logger.warning("[Fix322] 손절 설정 판정 실패 → 옛 동작: %s", e)

        return False, ""

    def evaluate_stop_loss(self, strategy_id: int) -> bool:
        strategy = self.strategy_repo.get_strategy(strategy_id)
        if not strategy:
            raise ValueError("Strategy not found")
        # 사용자 기획: SL 은 모든 단계가 진입된 후에만 발동.
        # 진입할 단계가 남아있으면 추가 진입(평단가 평균화) 기회를 먼저 줌.
        total_stages = self._get_total_stages(strategy)
        # 🚨 Fix 321: 단계마다 손절해야 하는 설계는 이 게이트를 면제받는다.
        _exempt, _why_ex = self._stage_gate_exempt(strategy)
        if not _exempt and (strategy.current_stage or 0) < total_stages:
            return False

        # 🌟🌟🌟 2026-06-11 사장님 critical 영구 fix v4 (BEATUSDT #110 청산 사건!):
        #
        # 사장님 명시 (= 2026-06-11):
        # "6단계를 뺀다고 포지션 진입가에서 손실 -80% 는 아니잖아!"
        # = SL = **포지션 진입가 (평단) 기준 ROI -80%!**
        # = 가격 변동만 봐야!
        # = 자본 (total_capital) 변경 = SL 영향 X!
        #
        # ⛔ 옛 silent bug (PR #57, 2026-06-09):
        # threshold = (total_capital / lev) × 80% = USDT 절대 한도
        # = 자본 변경 시 = 한도 변경 = silent bug!
        # = 사장님 6단계 취소 → total_capital 6100 → 2700 → 한도 -2440 → -1080 → 청산!
        #
        # 🛡 신 fix v4 (사장님 사상 100% 정확!):
        # 1. 평단 vs 현재가 = 가격 변동 % 계산
        # 2. × leverage = ROI %
        # 3. ROI <= -80% = SL 발동!
        # = total_capital 완전 무관 = 사장님 자본 100% 영구 보호!
        from app.core.risk_constants import (
            DEFAULT_SL_PCT_OF_CAPITAL,
            LEVERAGE_FALLBACK,
            PERCENT_DENOMINATOR,
        )
        from app.models.strategy_template import StrategyTemplate
        tpl = self.db.get(StrategyTemplate, strategy.strategy_template_id) if strategy.strategy_template_id else None
        sl_pct = (
            Decimal(str(tpl.stop_loss_percent_of_capital))
            if tpl and tpl.stop_loss_percent_of_capital and Decimal(str(tpl.stop_loss_percent_of_capital)) > 0
            else DEFAULT_SL_PCT_OF_CAPITAL  # template 미설정 시 default (v147 = 50%)
        )
        leverage = Decimal(str(strategy.leverage)) if strategy.leverage else LEVERAGE_FALLBACK

        # 🛡 평단 (= 포지션 진입가) 조회!
        avg_entry = Decimal(str(strategy.avg_entry_price)) if strategy.avg_entry_price else None
        # 🚨 2026-07-24 v127 CRITICAL fix: mark_price = Redis 우선 (헌법 6 단일 진실!)
        #   옛 silent bug: DB snapshot만 사용 = 최대 2분 stale!
        #   = SL 발동 2분 지연 = 사장님 자본 추가 손실!
        #   force_sl / stage_trigger 는 이미 Redis 우선. 여기만 옛 로직 = 대칭성 위반!
        from app.services.mark_price_cache import get_mark_price
        latest_position = self.position_repo.latest_by_strategy(strategy_id)
        _redis_mark = get_mark_price(strategy.symbol)
        if _redis_mark is not None:
            mark_price = Decimal(str(_redis_mark))
        elif latest_position and latest_position.mark_price:
            mark_price = Decimal(str(latest_position.mark_price))
        else:
            mark_price = None

        # 평단/현재가 미존재 시 = SL 검증 불가 = False
        if not avg_entry or not mark_price or avg_entry <= 0:
            return False

        # 🌟 사장님 사상 v4: ROI = (평단 vs 현재가) × leverage!
        # SHORT: 가격 하락 = 이익, 가격 상승 = 손실
        # LONG: 가격 상승 = 이익, 가격 하락 = 손실
        if strategy.side == "LONG":
            price_change_pct = ((mark_price - avg_entry) / avg_entry) * PERCENT_DENOMINATOR
        else:  # SHORT
            price_change_pct = ((avg_entry - mark_price) / avg_entry) * PERCENT_DENOMINATOR
        # ROI = 가격 변동 × leverage
        unrealized_roi = price_change_pct * leverage
        # SL 발동: ROI <= -80%
        # 🛡 Fix 486 (2026-11-11 사장님 「증거금을 넣으면 손절선도 따라 내려가게」 · 「운영중인 인스턴스도 모두」):
        #   사람이 「증거금 추가」를 한 전략은 추가분만큼 손절%가 넓어지고, 거래소 청산가 앞 버퍼에서 닫는다.
        #   기록된 추가가 없거나 스냅샷이 이상하면 _fol.applied=False = 옛 판정 그대로 (sl_margin_follow.py).
        #   옛 손절선을 넘었을 때만 계산한다 (I1: 새 판정이 손절 ⇒ 옛 판정도 손절 → 그 전엔 볼 필요가 없다).
        if unrealized_roi <= -sl_pct:
            from app.services.newpeak_live import no_stop
            if no_stop(strategy):
                return False   # Fix 602: 「손절 없이」로 연 새 최고점 사다리만 — 사장님이 직접 관리
        if unrealized_roi <= -sl_pct and self._margin_added_hold(strategy, "SL", unrealized_roi):
            return False   # Fix 492: 증거금 추가 인스턴스 = 우리 시스템은 청산하지 않음(바이낸스 강제청산까지)
        if unrealized_roi <= -sl_pct:
            _fol = self._margin_follow(strategy, sl_pct, leverage, avg_entry, mark_price, latest_position)
        else:
            _fol = _SMF.FollowResult(False, sl_pct, False, Decimal("0"), "옛 손절선 전")
        is_stop = _SMF.should_stop(roi=unrealized_roi, sl_pct=sl_pct, result=_fol)

        # 🌟 2026-08-06 v130 사장님 CRITICAL 요구:
        # '손실설정시 모든 단계가 진입한 상태에서 설정한 손실일때 정산이 진행되어야 해
        #  만약 다음단계가 남아 있는 경우에는 설정한 손실에서 청산되면 안된다'
        # = 다음 단계 미진입 시 = SL 발동 X!
        # = 사장님 사상: 다음 단계 = 손실 회복 기회!
        # 예: 3단계 세팅 + 1단계만 진입 + -10% 도달 = SL 발동 X (2, 3단계 남음!)
        #     3단계 모두 진입 + -10% 도달 = SL 발동 O
        if is_stop:
            # 활성 단계 수 vs 현재 진입 단계 비교
            from app.api.v1.strategies.helpers import _count_active_stages
            _total_stages = _count_active_stages(tpl)
            _current_stage = strategy.current_stage or 0
            _ex2, _why2 = self._stage_gate_exempt(strategy)   # Fix 321
            if not _ex2 and _current_stage < _total_stages:
                logger.info(
                    "[SL v130] 사장님 사상: SL 발동 조건 도달 (ROI %.2f%%) but "
                    "다음 단계 남음 (%s/%s) = 발동 X! 손실 회복 기회 유지!",
                    unrealized_roi, _current_stage, _total_stages,
                )
                return False  # SL 발동 X!

        if is_stop:
            current_loss_amount = Decimal(str(strategy.realized_pnl or 0)) + Decimal(str(strategy.unrealized_pnl or 0))
            self.db.add(RiskEvent(
                strategy_instance_id=strategy.id,
                event_type="STOP_LOSS_TRIGGERED",
                severity="CRITICAL",
                title="🛑 손절 발동 (Stop Loss)",
                message=(
                    f"평단 {avg_entry} → 현재가 {mark_price} = 가격 변동 {price_change_pct:.2f}% "
                    f"× lev {leverage}x = ROI {unrealized_roi:.2f}% (= 한도 -{sl_pct}% 도달) → 강제 전량 청산. "
                    f"(= 사장님 사상 2026-06-11 v4 — 포지션 진입가 기준 ROI -{sl_pct}%, 자본 무관!)"
                    + (f" 🛡 Fix 486: {_fol.reason}"
                       + (" — 거래소 청산 가드선 도달로 청산" if _fol.guard_hit and unrealized_roi > -_fol.sl_pct_effective else "")
                       if _fol.applied else "")
                ),
                event_payload={
                    "avg_entry_price": str(avg_entry),
                    "mark_price": str(mark_price),
                    "price_change_pct": str(price_change_pct),
                    "leverage": str(leverage),
                    "unrealized_roi": str(unrealized_roi),
                    "sl_pct": str(sl_pct),
                    "margin_follow": {
                        "applied": _fol.applied, "sl_pct_effective": str(_fol.sl_pct_effective),
                        "extra_margin": str(_fol.extra_margin), "guard_hit": _fol.guard_hit,
                        "guard_price": str(_fol.guard_price) if _fol.guard_price is not None else None,
                        "reason": _fol.reason,
                    },
                    "current_loss_amount": str(current_loss_amount),
                    "side": strategy.side,
                },
            ))
            strategy_stop_loss_total.labels(symbol=strategy.symbol, side=strategy.side).inc()
            self.db.flush()
        return is_stop

    def evaluate_force_stop_loss(self, strategy_id: int) -> bool:
        """손실 한도 강제 청산 평가 (FORCE_SL_LOSS_LIMIT_SPEC 2026-06-24).

        기존 evaluate_stop_loss 와 ROI 계산 동일, 단 차이:
          - 단계 게이트 없음 (= 아무 단계에서나 발동 — 물타기 전에 손절).
          - 전역 system_settings 의 force_sl_{long|short}_* 사용 (side별 독립).
          - mark_price = Redis 실시간 우선 (v51 단일 진실), miss 시 DB snapshot fallback.
            둘 다 없으면 False (= 가격 모르면 절대 청산 X — 안전 최우선).
        발동 시 RiskEvent(CRITICAL) 기록 후 True 반환 (실제 청산은 orchestrator).
        """
        strategy = self.strategy_repo.get_strategy(strategy_id)
        if not strategy:
            return False
        side = (strategy.side or "").upper()
        # 전역 설정(모든 전략 기본) + 전략별 override 우선 (NULL = 전역 상속).
        # 사장님 2026-06-24: "모두에게 같은 적용 + 각 전략에 우선하는 방식".
        from app.services.system_settings_service import SystemSettingsService
        g_enabled, g_threshold = SystemSettingsService(self.db).get_force_sl(side)
        enabled, threshold = resolve_force_sl(
            override_enabled=strategy.force_sl_enabled_override,
            override_roi=strategy.force_sl_roi_override,
            global_enabled=g_enabled,
            global_roi=g_threshold,
        )
        if not enabled or threshold <= 0:
            return False
        avg_entry = Decimal(str(strategy.avg_entry_price)) if strategy.avg_entry_price else None
        # mark_price: Redis 실시간 캐시 우선 (= 화면 현재가와 동일 소스, v51), miss 시 DB snapshot.
        from app.services.mark_price_cache import get_mark_price
        mark_price = get_mark_price(strategy.symbol)
        if mark_price is None or mark_price <= 0:
            latest_position = self.position_repo.latest_by_strategy(strategy_id)
            if latest_position and latest_position.mark_price:
                mark_price = Decimal(str(latest_position.mark_price))
        # 가격 정보 없으면 절대 청산 X (= 잘못된 데이터로 실자금 청산 금지)
        if avg_entry is None or mark_price is None or avg_entry <= 0 or mark_price <= 0:
            return False
        leverage = Decimal(str(strategy.leverage)) if strategy.leverage else Decimal("1")
        is_force = force_sl_should_trigger(
            side=side, avg_entry=avg_entry, mark_price=mark_price,
            leverage=leverage, enabled=enabled, threshold=threshold,
        )
        if not is_force:
            is_force = self._liq_guard(strategy, side, avg_entry, mark_price)       # 🎯 Fix 544 강제청산보다 먼저
        # 🛡 Fix 486 (2026-11-11): 강제손절도 증거금 추가를 따라간다 (최종 손절과 같은 배율·같은 청산 가드).
        #   옛 기준을 넘었을 때만 계산하고, 넓어진 기준 또는 (청산 가드 + 옛 기준)일 때만 발동 —
        #   옛 규칙보다 일찍 닫는 경우는 없다.
        if is_force and self._margin_added_hold(strategy, "강제손절", Decimal("0")):
            return False   # Fix 492: 증거금 추가 인스턴스 = 우리 시스템은 청산하지 않음
        if is_force:
            _fol_f = self._margin_follow(strategy, threshold, leverage, avg_entry, mark_price, None)
            if _fol_f.applied:
                is_force = _fol_f.guard_hit or force_sl_should_trigger(
                    side=side, avg_entry=avg_entry, mark_price=mark_price,
                    leverage=leverage, enabled=enabled, threshold=_fol_f.sl_pct_effective,
                )
                if not is_force:
                    logger.info("[Fix486] #%s %s 강제손절 보류 — %s", strategy.id, strategy.symbol, _fol_f.reason)
        # 🌟 2026-08-06 v130 사장님 CRITICAL:
        # 다음 단계 미진입 시 = force SL도 발동 X! (손실 회복 기회 유지!)
        #
        # ══════════════════════════════════════════════════════════════════
        # 🚨 Fix 177 (2026-08-27 사장님 질문에서 발견):
        #   "포지션 1단계진입후 -5%손실이면 다음단계로 넘어갈때
        #    청산하고 다음단계 포지션에 들어가나요?"
        #   → 확인해보니 **안 들어갔다.** 이 v130 게이트가 막고 있었다.
        #
        # v130 게이트는 「물타기 모델」 전제다 — 청산하지 않고 다음 단계를 더 태워
        # 평단을 개선하는 방식. 그래서 단계가 남아 있으면 손절을 미룬다.
        #
        # 그런데 사장님은 2026-08-26 에 **청산 후 대체 모델**을 선택하셨다:
        #   "복잡하면 10 -5%일때 청산하고 다음단계 모니터링 대기해도 됩니다."
        #   "1단계 진입후 포지션 300진입후 손실이 -5%면 청산하고 다음단계 600 모니터링"
        # 이 모델에서는 **-5% 청산이 반드시 일어나야** LIQUIDATED_WAITING_RETRY 로 가고
        # 다음 단계 모니터링이 시작된다. v130 게이트가 그 첫 단추를 막고 있었다.
        #
        # 게다가 Fix 133(사다리 3칸)으로 template 이 제대로 3단계가 되면서
        # `1 < 3` 이 성립해 **이 게이트가 오히려 더 확실하게 작동**하게 됐다.
        # (그 전에는 1단계짜리 template 이라 1 >= 1 로 통과했었다.)
        #
        # 해법: 「청산 후 재진입」을 켠 전략은 청산 후 대체 모델이므로 게이트를 건너뛴다.
        #   retry_after_liquidation_enabled = 사장님이 명시적으로 그 모델을 고른 신호다.
        #   끈 전략(기존 방식/물타기)은 v130 동작 그대로 — 남의 전략을 바꾸지 않는다.
        # ══════════════════════════════════════════════════════════════════
        if is_force:
            # 🚨 Fix 321: 면제 판정을 공용 메서드로 모았다 (세 게이트 동일 규칙).
            _exempt_fsl, _why_fsl = self._stage_gate_exempt(strategy)
            if _exempt_fsl:
                logger.info(
                    "[force_sl Fix177/178] #%s %s = 단계 게이트 건너뜀 (-%s%% 청산)",
                    strategy.id,
                    _why_fsl,
                    threshold,
                )
            else:
                from app.api.v1.strategies.helpers import _count_active_stages
                from app.models.strategy_template import StrategyTemplate as _TmplM_fsl
                _tpl_fsl = self.db.get(_TmplM_fsl, strategy.strategy_template_id) if strategy.strategy_template_id else None
                _total_stages_fsl = _count_active_stages(_tpl_fsl)
                _current_stage_fsl = strategy.current_stage or 0
                if _current_stage_fsl < _total_stages_fsl:
                    # 🚨 Fix 235: 도달 불가능한 단계는 손절을 잠그지 못한다.
                    #   그 단계에 도달했을 때의 ROI 가 -100% 를 넘으면 증거금이 이미
                    #   전부 사라진 뒤라 거래소 청산이 먼저 온다 = 증명 가능한 도달 불가.
                    #
                    # 🛡 기본값 OFF (Fix 198 의 교훈).
                    #   이 게이트를 푸는 순간 해당 전략은 **다음 사이클에 즉시 손절**된다.
                    #   #1873 은 미실현 -746 이므로 켜는 순간 그 손실이 확정된다.
                    #   그래서 켜기 전에는 **예고 로그만** 남긴다 — 사장님이 대상 목록을
                    #   눈으로 보고 결정하신 뒤 설정으로 켠다.
                    #   설정 키: force_sl_unlock_unreachable_stage
                    _roi_at_next = self._roi_if_next_stage_reached(
                        strategy, side, avg_entry, leverage
                    )
                    _unlock = False
                    if _roi_at_next is not None and _roi_at_next <= Decimal("-100"):
                        _unlock = SystemSettingsService(self.db).get_bool(
                            "force_sl_unlock_unreachable_stage", False
                        )
                        logger.warning(
                            "[force_sl Fix235] #%s %s 다음 단계 도달 불가 "
                            "(도달 시 ROI %.1f%% <= -100%%, %s/%s) — %s",
                            strategy.id, strategy.symbol, _roi_at_next,
                            _current_stage_fsl, _total_stages_fsl,
                            "게이트 해제 = 손절 진행"
                            if _unlock
                            else "설정 OFF = 보류 유지 (켜면 즉시 손절된다)",
                        )
                    if not _unlock:
                        logger.info(
                            "[force_sl v130] 사장님 사상: 발동 조건 도달 but 다음 단계 남음 (%s/%s) = 발동 X!",
                            _current_stage_fsl, _total_stages_fsl,
                        )
                        return False
        if is_force:
            from app.core.risk_constants import PERCENT_DENOMINATOR
            if side == "LONG":
                price_change_pct = ((mark_price - avg_entry) / avg_entry) * PERCENT_DENOMINATOR
            else:
                price_change_pct = ((avg_entry - mark_price) / avg_entry) * PERCENT_DENOMINATOR
            roi = price_change_pct * leverage
            # 🚨 Fix 197: 청산 **순간**의 최종 극값을 남긴다.
            #   판정은 이미 위에서 끝났으므로 되먹임이 없고, force SL 시 roi 는 반드시
            #   음수라 max_loss_pct 만 갱신된다 — 트레일링의 입력인 max_profit_pct 는
            #   건드리지 않는다. 「진입 직후 즉시 손절」 표본의 극값 결손을 메운다.
            self._update_pnl_extremes(strategy, roi)
            # 🧾 Fix 357 (2026-09-07): 이 이벤트는 「도달 **판정**」이지 실행이 아니다. 실행(전량/부분/잔량 유지)은
            #   tp_sl_orchestrator 가 단계 규칙(Fix 319/326/332)으로 정한다. 옛 문구 「전량 강제 청산 + 전략 종료」는
            #   1단계 10 USDT 잔량이 유지(skip)될 때 거짓이었고, 15초마다 다시 써서 「손절 지연 51건 −994」로 오독됐다
            #   (실측: 지연으로 커진 손실 0, 손실은 2·3단계·피라미딩 진입 자리). → 문구를 사실대로, 같은 전략 60분 안 중복 억제.
            if force_sl_event_recently_recorded(self.db, strategy.id):
                return is_force
            self.db.add(RiskEvent(
                strategy_instance_id=strategy.id,
                event_type="FORCE_STOP_LOSS_TRIGGERED",
                severity="CRITICAL",
                title=f"🛑 손실 한도 도달 — #{strategy.id} {strategy.symbol} {side} (실행은 단계 규칙이 결정)",
                message=(
                    f"평단 {avg_entry} → 현재가 {mark_price} = 가격 변동 {price_change_pct:.2f}% "
                    f"× lev {leverage}x = ROI {roi:.2f}% (= 사장님 한도 -{threshold}% 도달). "
                    f"실행은 tp_sl 이 정한다: 전량 / 부분(10 USDT 잔량 유지, Fix 319) / 잔량 유지·다음 단계 대기(Fix 326). "
                    f"잔량 유지로 건너뛴 사이클은 FORCE_SL_RESIDUE_KEPT 로 따로 남는다. (FORCE_SL 2026-06-24, 아무 단계에서나 판정)"
                ),
                event_payload={
                    "avg_entry_price": str(avg_entry),
                    "mark_price": str(mark_price),
                    "price_change_pct": str(price_change_pct),
                    "leverage": str(leverage),
                    "unrealized_roi": str(roi),
                    "threshold": str(threshold),
                    "side": side,
                    "current_stage": strategy.current_stage,
                },
            ))
            self.db.flush()
        return is_force

    def evaluate_take_profit_level(self, strategy_id: int) -> str | None:
        """현재 PnL 기준 다음 익절 액션을 결정한다.

        반환 값:
          - "TP1"~"TP5" : 해당 단계 PnL% 도달
          - "TRAILING_TP" : 피크가 +20% 위로 갔다가 다시 +20% 이하로 내려옴
          - None : 아직 익절 조건 미달

        TP1~3 은 template 에 항상 채워져 있고, TP4/5 는 nullable — NULL 이면 미사용.
        평가 우선순위: 가장 높은 % (TP5→TP4→TP3→...) 부터 검사.
        """
        from app.models.strategy_template import StrategyTemplate

        strategy = self.strategy_repo.get_strategy(strategy_id)
        latest_position = self.position_repo.latest_by_strategy(strategy_id)
        if not strategy or strategy.avg_entry_price is None:
            return None
        avg_entry = Decimal(str(strategy.avg_entry_price))
        # 🚨 2026-07-24 v127 CRITICAL fix: mark_price = Redis 우선 (헌법 6 단일 진실!)
        #   옛 silent bug: DB snapshot only = 2분 stale = TP 발동 지연 + trailing peak 손실!
        from app.services.mark_price_cache import get_mark_price
        _redis_mark = get_mark_price(strategy.symbol)
        if _redis_mark is not None:
            mark_price = Decimal(str(_redis_mark))
        elif latest_position and latest_position.mark_price is not None:
            mark_price = Decimal(str(latest_position.mark_price))
        else:
            return None
        # raw 가격 변동률에 레버리지 곱해서 사용자 실제 ROI 로 변환.
        # 이 한 곳에서 변환하면 TP1~5, 트레일링, 크라이시스, peak 추적, max_loss/profit 모두
        # 자동으로 leveraged ROI 기준으로 동작.
        from app.core.risk_constants import LEVERAGE_FALLBACK, PERCENT_DENOMINATOR
        raw_pnl_pct = ((mark_price - avg_entry) / avg_entry) * PERCENT_DENOMINATOR if strategy.side == "LONG" else ((avg_entry - mark_price) / avg_entry) * PERCENT_DENOMINATOR
        leverage = Decimal(str(strategy.leverage)) if strategy.leverage else LEVERAGE_FALLBACK
        pnl_ratio = raw_pnl_pct * leverage

        # ─────────── PnL 추적 + 크라이시스 모드 검사 (Phase D-1) ───────────
        # 2026-05-04: -50% 임계 알림 — _update_pnl_extremes 가 max_loss_pct 갱신하므로
        # 호출 전 prev 값 캡처해서 임계 교차 (prev > -50, new ≤ -50) 1회 감지.
        prev_max_loss = strategy.max_loss_pct
        self._update_pnl_extremes(strategy, pnl_ratio)
        new_max_loss = strategy.max_loss_pct
        self._maybe_send_loss_threshold_alert(strategy, prev_max_loss, new_max_loss)
        # 2026-06-03 신규: SL 진행률 80% 도달 시 1회 알림 (사장님 사상 PR #57 자본 기준).
        # PR #64 의 시각화 (빨강 배지) + Telegram 즉시 인지 = 사장님 운영 안전 보강.
        self._maybe_send_sl_progress_alert(strategy)
        if not strategy.crisis_mode_triggered_at and self._should_trigger_crisis_mode(strategy, pnl_ratio):
            self._enter_crisis_mode(strategy)

        # 피크 갱신 — Redis stored + DB max_profit_pct fallback 중 진정한 max.
        # 2026-05-06 fix (#103): Redis key 휘발 시 DB historical peak 으로 fallback.
        peak = self._update_peak_pnl(strategy_id, pnl_ratio, strategy.max_profit_pct)

        # 템플릿에서 모든 TP 임계치 가져오기 (TP1~TP20, 2026-05-06 사용자 요청).
        # 🚨 2026-07-24 v126 CRITICAL: 사장님 #505 DEXEUSDT 사고!
        #   옛 template = TP1~TP10만 = TP10에서 100% 청산 = 사장님 원한 TP20까지 X!
        # 신 로직: TP11~TP20 NULL 이면 = auto-extend (이전 값 + 5%씩 증가)!
        #   = 사장님 = template 편집 안 해도 = TP20까지 사용 가능!
        tpl = self.db.get(StrategyTemplate, strategy.strategy_template_id)
        tp_levels: list[tuple[str, Decimal]] = []
        # 1) 먼저 = template의 명시된 TP1~TP20 수집 (오름차순!)
        _tpl_vals: dict[int, Decimal] = {}
        for n in range(1, 21):
            attr = f"tp{n}_percent"
            val = getattr(tpl, attr, None) if tpl else None
            if val is not None:
                _tpl_vals[n] = Decimal(str(val))
        # 2) auto-extend: 마지막 명시된 TP 이후 = 5%씩 자동 증가!
        # ══════════════════════════════════════════════════════════════════
        # 🚨 Fix 184 (2026-08-27): 생성 범위를 20 → TOTAL_TP_LEVELS(10) 로 좁힌다.
        #
        # 시스템 전체가 TP10 까지만 지원한다:
        #   strategy_status.py:21  TOTAL_TP_LEVELS = 10
        #   상태값도 TP1_DONE_PARTIAL ~ TP10_DONE_PARTIAL 뿐이고,
        #   :581 TP_LABEL_TO_IDX 도 TP1~TP10 만 담는다.
        # → TP11~TP20 은 만들어져도 `.get(label, -1)` = -1 이 되어
        #   **어떤 ROI 에서도 절대 선택되지 않는다** (실측 확인: TP10 완료 후
        #   ROI 200% 에서도 TP11 이 나오지 않음).
        # 죽은 항목을 20개까지 만들어 로그를 채우면 진단이 어려워지므로 끊는다.
        # ⚠️ TP11+ 를 진짜로 쓰려면 TOTAL_TP_LEVELS 와 상태값 정의를 함께 늘려야 한다
        #    (reconcile / zombie_guardian / daily_loss 가 모두 그 상수를 참조한다).
        # ══════════════════════════════════════════════════════════════════
        from app.core.strategy_status import TOTAL_TP_LEVELS as _MAX_TP
        _all_tps: dict[int, Decimal] = {
            n: v for n, v in _tpl_vals.items() if n <= _MAX_TP
        }
        if _all_tps:
            _last_n = max(_all_tps.keys())
            _last_v = _all_tps[_last_n]
            for n in range(_last_n + 1, _MAX_TP + 1):
                _last_v = _last_v + Decimal("5")
                _all_tps[n] = _last_v
        # 3) TP10..TP1 순 (내림차순) — 옛 로직과 동일하게 tp_levels 채움
        for n in range(_MAX_TP, 0, -1):
            if n in _all_tps:
                tp_levels.append((f"TP{n}", _all_tps[n]))

        # ─────────── 크라이시스 모드 — TP 임계치 override (사용자 기획) ───────────
        # 정상 모드: TP1 = 사장님 옵션 (10/15/20/25) 또는 template default, TP2-4 = template
        # 크라이시스: TP1/2/3/4 = 5/10/15/20% (= 옛 그대로, 사장님 옵션 무시)
        # TP5 는 크라이시스 모드에서 사용 안 함 (4단계 TP 까지만)
        #
        # 🌟 2026-06-10 v30 사장님 critical 결정 (= Crisis 모드 영구 비활성!):
        # > '크라이스에서 계속 오류가 나는것 같은데 이기능을 취소하고 세팅된 율로 적용해줘'
        # = Crisis 옵션 무시 = 사장님 설정 TP1~TP4 항상 우선!
        # = 옛 Crisis = 사장님이 임의 조정 자율
        #
        # 신 정책:
        # - crisis_mode_triggered_at 있는 strategy (= 옛 진입) = TP override 안 함
        # - 사장님 TP1 옵션 = 항상 우선 적용
        # 🚨 2026-07-18 v105+v115 사장님 CRITICAL fix: TP1 옵션 = 모든 TP 상향 + 끔!
        # v105: TP1 옵션 = max(override, val) (모든 TP 이상만!)
        # v115 (사장님 신 요구!): tp1_pct_override = 0 = 「TP 완전 끔!」
        #   = TP 자동 발동 X = 사장님 수동 관리!
        if strategy.tp1_pct_override is not None:
            _override = Decimal(str(strategy.tp1_pct_override))
            # 🚨 v115: 0 = 「TP 끔」 = tp_levels 전체 비움!
            if _override == 0:
                logger.info(
                    "[risk] v115 사장님 TP 완전 끔! strategy=%s (TP 자동 발동 X = 수동!)",
                    strategy.id,
                )
                tp_levels = []  # 전체 TP 비활성!
            else:
                # 🚨 2026-08-10 v131 사장님 CRITICAL fix (#838 BMTUSDT 초과 청산 사례!):
                # 옛 v105 = tp_levels = [(label, max(_override, val)) for ... ]
                # = 모든 TP 임계를 override 값 이상으로 강제!
                # = 사장님 신 default (TP1_override=25%, template TP4=25%) 시:
                #   TP1 = max(25, 10) = 25!
                #   TP2 = max(25, 15) = 25!
                #   TP3 = max(25, 20) = 25!
                #   TP4 = max(25, 25) = 25!
                # = TP1-4 임계 = 모두 25%! = 동시 발동! = 초과 청산!
                # = #838 BMTUSDT = TP4 audit "의도 25% vs 실제 30.96%" 사고 원인!
                #
                # 신 v131 = TP1만 override! (사장님 원 사고!)
                # = TP2-10은 = template 원값 그대로!
                # = 사장님 template 세팅 = 자율 존중!
                # = 각 TP = 순차 발동 (tp_sl_orchestrator!)
                #
                # ══════════════════════════════════════════════════════════════
                # 🚨 Fix 183 (2026-08-27): v131 이 **엉뚱한 칸**에 override 를 넣고 있었다.
                #
                # tp_levels 는 :441 에서 **TP20 → TP1 내림차순**으로 채워진다.
                #   → tp_levels[0] 은 TP1 이 아니라 **TP20** 이다.
                # 그런데 `idx == 0` 에 override 를 넣었다 = TP20 을 덮어썼다.
                # 게다가 :581 `TP_LABEL_TO_IDX` 는 **TP1~TP10 만** 담고 있어
                # TP20 은 `.get(label, -1)` 로 -1 이 되고, 조건이 `-1 > cur_done_idx(-1)`
                # = False → **TP20 은 어떤 경우에도 선택되지 않는다.**
                #   = 사장님이 화면에서 고른 TP1 % 가 **완전히 죽어 있었다.**
                #
                # 실측 (배포 로그):
                #   strategy=1577 TP1_override=20.00 → tp_levels=[('TP20', 20.00), ...
                #                                                  ..., ('TP1', 10.0000)]
                #   → ROI 10% 에서 TP1 발동. 사장님이 지정한 20% 는 무시.
                #
                # 사장님 지시 (2026-08-27): "전략 인스턴스에 설정하는 옵션이 우선으로
                #   적용되어야 해 지금까지 절대적인 로직이야"
                #
                # 신: **label 로** 찾아 TP1 에 넣는다 (인덱스 위치에 의존하지 않는다).
                #     TP2~TP20 은 v131 의도대로 template 원값을 유지한다
                #     (= v105 의 max() 로 되돌리지 않는다 → #838 동시청산 재발 없음).
                # ══════════════════════════════════════════════════════════════
                # ══════════════════════════════════════════════════════════════
                # 🚨 Fix 184 (2026-08-27 사장님): 사다리 **전체를 TP1 기준으로 이동**.
                #
                # 사장님: "지금 기본 tp1 ~ tp20 단계를 사용하면 안될까?"
                #
                # TP1 만 바꾸면 사다리가 뒤집혀 **연쇄 발동**이 난다 (실측 시뮬레이션):
                #     TP1=20(설정) TP2=15 TP3=20 …  → ROI 20% 에서
                #     TP1 → TP2 → TP3 가 **45초 안에 연달아** 나간다.
                #     TP2·TP3 임계가 이미 지나 있기 때문. = #838 동시청산과 같은 결과.
                #
                # 해법: TP1 을 사장님 설정값으로 옮기고 **나머지도 같은 폭만큼 이동**한다.
                #     template 10/15/20/25, 설정 20  →  shift +10  →  20/25/30/35
                #   · TP1 = 정확히 사장님 설정값 (절대 우선)
                #   · 단계 간격은 template 그대로 유지 (사장님이 정한 간격 존중)
                #   · 단조 증가가 보장되어 연쇄 발동이 원천 차단된다
                # ══════════════════════════════════════════════════════════════
                _tp1_base = _all_tps.get(1)
                if _tp1_base is not None:
                    _shift = _override - Decimal(str(_tp1_base))
                    tp_levels = [(label, val + _shift) for label, val in tp_levels]
                else:
                    # template 에 TP1 이 없으면 TP1 만 지정 (이동 기준이 없다)
                    tp_levels = [
                        (label, _override if label == "TP1" else val)
                        for label, val in tp_levels
                    ]
                    _shift = None
                logger.info(
                    "[risk] Fix183/184 TP1 옵션 적용 strategy=%s TP1_override=%s "
                    "shift=%s → %s",
                    strategy.id, _override, _shift,
                    ", ".join(
                        f"{l}={v}" for l, v in
                        sorted(tp_levels, key=lambda x: int(x[0][2:]))[:5]
                    ),
                )

        # 2026-05-04 critical fix (사용자 #98 LABUSDT 사례):
        # 트레일링 체크가 TP threshold loop 보다 우선해야 함.
        # 2026-05-07 v2: TP3 (idx 2) 발동 후부터 trailing armed.
        # 2026-05-12 새벽 v3: TP4 강제로 변경.
        # 2026-05-12 저녁 v4: v3 → v2 revert (사용자 본래 의도 TP3+).
        # 2026-05-12 밤 v5: v4 + 「current_stage >= 3」 추가 조건.
        # 즉 두 조건 동시 만족 필요:
        #   ① TP3 발동 (status >= TP3_DONE_PARTIAL)
        #   ② 진입 단계 3 이상 (current_stage >= 3)
        # 2단계까지만 진입한 strategy 의 짧은 잔량 trailing 청산 무력화 (사용자 의도).
        TRAILING_ARMED_STATUSES = (
            {f"TP{n}_DONE_PARTIAL"
             for n in range(TRAILING_MIN_TP_INDEX, TOTAL_TP_LEVELS + 1)}   # Fix 186
            | {"TRAILING_ARMED"}
        )
        # 🌟 2026-06-08 사장님 trailing retrace 옵션 (alembic 0017):
        # NULL/5 = default (옛 동작), 10/15/20 = 사장님 선택 (= buffer 더 큼)
        # spec: TRAILING_RETRACE_POLICY_SPEC_2026-06-08.md
        _strategy_retrace = (
            Decimal(str(strategy.trailing_retrace_pct))
            if strategy.trailing_retrace_pct is not None
            else TRAILING_TP_RETRACE_AMOUNT  # global default = 5
        )
        # 🚨 2026-07-24 v127 HIGH fix: TP1_override=0 (「TP 완전 끔」) = TRAILING도 차단!
        # 옛 silent bug: v115 tp_levels=[] 만 비웠고 = 아래 trailing 분기 = 여전히 발동!
        # = 사장님 「TP 끔」 후 자동 청산 발생 = 「수동 관리」 의도 정면 위반!
        _tp1_override = strategy.tp1_pct_override
        if _tp1_override is not None and Decimal(str(_tp1_override)) == 0:
            # TP 완전 끔 = trailing도 차단!
            pass  # TP + TRAILING 모두 발동 X (수동 관리 모드!)
        # 🌟 2026-08-09 v131 사장님 정확 요구:
        #   1. TP1_override >= 20% 세팅 (사장님 선택!)
        #   2. TP1 실제 발동 (첫 익절 완료!)
        #   3. 남은 qty = 트레일링 활성!
        #   4. peak - retrace 하락 시 = 강제 청산!
        # = 사장님: '첫 익절 실행된후에 최고가 대비 하락하면 청산'
        _tp1_override_val = strategy.tp1_pct_override
        # Fix 31 v230 (2026-08-23): TP1 값 무관 트레일링!
        # 사장님 verbatim: "tp1 실행후 -5% 회기하면 청산" (값 무관!)
        _tp1_active = (
            _tp1_override_val is not None
            and Decimal(str(_tp1_override_val)) > Decimal("0")
        )
        # 첫 TP 발동 status (TP1~TP10)
        _TP_ANY_TRIGGERED = (
            {f"TP{n}_DONE_PARTIAL" for n in range(1, TOTAL_TP_LEVELS + 1)}   # Fix 186
            | {"TRAILING_ARMED"}
        )
        _any_tp_triggered = (strategy.status or "").upper() in _TP_ANY_TRIGGERED
        # ═══════════════════════════════════════════════════════════════
        # 🚨 Fix 335 (2026-09-03): `peak >= TP1값` 조건이 트레일링을 **사실상 죽였다**
        #
        #   사장님 verbatim (2026-08-23): "tp1 실행후 -5% 회기하면 청산" — **값 무관**.
        #   그런데 아래 조건은 「정점이 TP1 설정값(보통 15%) 이상일 때만」이었다.
        #   실측: **607건 중 ROI +15% 도달이 3건(0.5%)**. 즉 0.5% 에서만 켜지는 기능.
        #   #2090 MAGMAUSDT: TP1 이 실제로 25% 청산됐는데 정점 ROI 0.98% 라 영영 무장 안 됨.
        #
        #   → 기본은 사장님 사양(값 무관). 옛 동작은 설정으로 되돌린다:
        #     trailing_require_peak_ge_tp1 = 1
        #   ⚠️ 되돌림 폭(_strategy_retrace)은 건드리지 않는다 — 메모리 실측
        #     「트레일링 3%p 는 현행이 최고(내 가설 반증)」.
        # ═══════════════════════════════════════════════════════════════
        _require_peak_ge_tp1 = False
        try:
            from app.models.system_setting import SystemSetting as _SS335
            _row335 = self.db.get(_SS335, "trailing_require_peak_ge_tp1")
            if _row335 is not None and _row335.value is not None:
                _require_peak_ge_tp1 = str(_row335.value).strip().lower() in ("1", "true", "on", "yes")
        except Exception as _e335:      # 설정 조회 실패가 익절을 막으면 안 된다 → 사장님 사양 유지
            logger.debug("[Fix335] 설정 조회 실패 → 값 무관(기본): %s", _e335)
        _peak_ok = (not _require_peak_ge_tp1) or (peak >= Decimal(str(_tp1_override_val)))
        if (
            _tp1_active  # 사장님 옵션 20% 이상!
            and _any_tp_triggered  # 첫 익절 발동 확인!
            and _peak_ok  # Fix 335: 기본 「값 무관」 — 설정으로만 옛 조건(peak >= TP1값) 복귀
            and pnl_ratio <= (peak - _strategy_retrace)
            and pnl_ratio < peak
        ):
            logger.info(
                "[trailing Fix31] TP1_override=%.2f%% (Fix 31 값 무관!) + "
                "첫 TP 발동 (%s) + peak=%.2f%% → 회귀 청산! "
                "(pnl=%.2f%% <= peak - retrace %.2f%%)",
                _tp1_override_val, strategy.status, peak, pnl_ratio, _strategy_retrace,
            )
            return "TRAILING_TP"
        # 옛 로직 (backward-compat): TP3+ 발동 + stage 3+
        elif (
            (strategy.status or "").upper() in TRAILING_ARMED_STATUSES
            and (strategy.current_stage or 0) >= TRAILING_MIN_STAGE
            and peak >= TRAILING_TP_PEAK_THRESHOLD
            and pnl_ratio <= (peak - _strategy_retrace)
            and pnl_ratio < peak
        ):
            return "TRAILING_TP"

        # 2026-05-04 critical fix #2 (사용자 #98 — TP2 silent skip 사례):
        # 이전 로직은 descending sort 라 한 tick 에 여러 TP 임계 통과 시
        # (e.g. pnl 22% 인데 TP1=10/TP2=15/TP3=20 모두 도달) "TP3" 즉시 반환.
        # orchestrator 가 cur_done_idx (TP1=0) < tp_idx (TP3=2) 면 fire — TP2 skip!
        # → TP2 의 청산 비율 (25%) 영구 누락.
        #
        # Fix: ascending + 다음 미발동 TP 만 반환.
        # status 의 cur_done_idx 를 여기서 직접 참고해 다음 단계 TP 1개씩 반환.
        # 한 tick 1회 발동, 다음 tick 다음 TP — 점진적이지만 누락 없음.
        # 2026-05-06: TP1~10 단계 동적 (사용자 요청 10단계 확장).
        TP_DONE_INDEX = {f"TP{n}_DONE_PARTIAL": n - 1
                         for n in range(1, TOTAL_TP_LEVELS + 1)}   # Fix 186
        TP_DONE_INDEX["TP2_DONE"] = 1  # legacy 호환
        TP_LABEL_TO_IDX = {f"TP{n}": n - 1 for n in range(1, TOTAL_TP_LEVELS + 1)}   # Fix 186
        cur_done_idx = TP_DONE_INDEX.get((strategy.status or "").upper(), -1)

        # ══════════════════════════════════════════════════════════════════
        # 🚨 Fix 183 (2026-08-27): 「임계 오름차순」이 아니라 **TP 번호 순**으로 본다.
        #
        # 옛 코드는 `sorted(tp_levels, key=lambda x: x[1])` = 임계가 낮은 것부터였다.
        # TP1 override 가 살아나면 사다리가 단조롭지 않을 수 있다:
        #     TP1=20(override)  TP2=15(template)  TP3=20 ...
        # 이때 임계 오름차순이면 ROI 15% 에서 **TP2 가 TP1 보다 먼저** 발동하고,
        # 그러면 cur_done_idx=1 이 되어 TP1(idx 0)은 `0 > 1` 이 거짓 →
        # **TP1 이 영원히 건너뛰어진다.**
        #
        # TP 는 원래 번호 순으로 차례차례 나가는 것이므로 번호 순으로 판정한다:
        #   「아직 안 끝난 것 중 가장 앞 번호」가 임계를 넘었으면 그것을 낸다.
        #
        # ⚠️ 정상 사다리(TP1<TP2<TP3…)에서는 두 방식의 결과가 **완전히 같다**.
        #    달라지는 건 위처럼 뒤집힌 경우뿐이다 (검증 테스트로 고정).
        # ══════════════════════════════════════════════════════════════════
        for label, threshold in sorted(
            tp_levels, key=lambda x: TP_LABEL_TO_IDX.get(x[0], 999)
        ):
            idx = TP_LABEL_TO_IDX.get(label, -1)
            if idx <= cur_done_idx:
                continue          # 이미 끝난 단계
            if pnl_ratio >= threshold:
                return label
            # 아직 이 단계 임계에 못 미쳤다 → 뒤 단계도 보지 않는다 (순차 발동)
            return None

        return None

    @staticmethod
    def _peak_redis_key(strategy_id: int) -> str:
        return f"strategy:{strategy_id}:peak_pnl_pct"

    def _update_peak_pnl(
        self,
        strategy_id: int,
        current_pnl_pct: Decimal,
        db_max_profit_pct: Decimal | float | str | None = None,
    ) -> Decimal:
        """Strategy 별 PnL% 피크 갱신 + 진정한 피크 반환.

        2026-05-06 critical fix (사용자 #103 FHEUSDT 사례):
          이전엔 Redis stored 만 봐서, Redis key 가 휘발 (TTL 만료 / 재시작 / evict)
          되면 현재 PnL 이 새 peak 가 되어 trailing 무력화.
          예: 20% 까지 갔다가 7% 회귀 → Redis 사라짐 → 새 peak=7% → trailing 평가
              7 <= 7-5=2 false → 미발동 (실제론 피크 -13% 회귀로 발동했어야).

          Fix: strategy.max_profit_pct 를 fallback 으로 사용 — 진정한 historical
          peak 보존. true_peak = max(current, redis_stored, db_max_profit).
          Redis 가 stale / missing 이면 fallback 으로 갱신.
        """
        fallback = (
            Decimal(str(db_max_profit_pct))
            if db_max_profit_pct is not None
            else Decimal("-9999")
        )
        try:
            client = get_redis_client()
            key = self._peak_redis_key(strategy_id)
            stored = client.get(key)
            stored_dec = (
                Decimal(stored.decode("utf-8") if isinstance(stored, bytes) else stored)
                if stored else Decimal("-9999")
            )
            # 진정한 peak — current, Redis, DB max_profit 셋 중 최대
            true_peak = max(current_pnl_pct, stored_dec, fallback)
            # Redis 가 stale 또는 missing — true_peak 로 갱신
            if true_peak > stored_dec:
                client.set(key, str(true_peak), ex=PEAK_REDIS_TTL_SECONDS)
            return true_peak
        except Exception:  # pragma: no cover - Redis 장애 시에도 익절은 동작해야 함
            # Redis 자체 실패: current vs DB fallback 중 큰 값
            return max(current_pnl_pct, fallback)

    def reset_peak_pnl(self, strategy_id: int) -> None:
        """전략 종료/재진입 시 피크 리셋."""
        try:
            client = get_redis_client()
            client.delete(self._peak_redis_key(strategy_id))
        except Exception:
            pass

    # ─────────── 크라이시스 복구 모드 + PnL 추적 (Phase D-1) ───────────

    def _update_pnl_extremes(self, strategy, pnl_ratio: Decimal) -> None:
        """매 PnL 평가 시 max_loss/max_profit 갱신. DB commit 은 호출자 또는 다음 commit 시점.

        Bug fix (2026-04-30 evening): 이전엔 max_loss_pct is None 인 첫 호출에 양수 pnl 이
        들어가면 max_loss_pct 가 양수로 세팅되는 버그. #54 AIOTUSDT (max_loss=+10.71%) /
        #55 SKYAIUSDT (max_loss=+12.26%) 사례. 의미상 max_loss 는 음수, max_profit 은 양수만.

        - pnl_ratio < 0: max_loss_pct 후보 (더 깊은 손실로만 갱신)
        - pnl_ratio > 0: max_profit_pct 후보 (더 큰 이익으로만 갱신)
        - pnl_ratio == 0: 둘 다 갱신 안 함
        """
        if pnl_ratio < 0:
            if strategy.max_loss_pct is None or pnl_ratio < Decimal(str(strategy.max_loss_pct)):
                strategy.max_loss_pct = pnl_ratio
        elif pnl_ratio > 0:
            if strategy.max_profit_pct is None or pnl_ratio > Decimal(str(strategy.max_profit_pct)):
                strategy.max_profit_pct = pnl_ratio

    def _should_trigger_crisis_mode(self, strategy, current_pnl_pct: Decimal) -> bool:
        """크라이시스 모드 진입 조건.

        🌟 2026-06-10 v30 사장님 critical 결정 (= 영구 비활성화!):
        > '크라이스에서 계속 오류가 나는것 같은데 이기능을 취소하고
        >  세팅된 율로 적용해줘 이건 사용자가 임의 세팅하면 될것 같아'
        = 사장님 결정: Crisis 모드 = 영구 비활성!
        = TP1~TP4 + Trailing = 사장님 설정 그대로 사용
        = 사장님 운영자 = 임의 조정 자율
        = silent bug 원천 차단!

        옛 기획 (= 사장님 결정으로 폐기):
        - v2: 모든 stage 진입 완료 + max_loss ≤ -50% 도달
        - v3: 임계 사용자 정의 가능
        - v4: ad-hoc 안전망

        신 v30: 무조건 False (= Crisis 자동 진입 영원히 X)
        """
        # 🌟 v30 사장님 결정: Crisis 모드 영구 비활성화!
        return False
        # 옛 코드 (= 사장님 결정으로 비활성):
        if strategy.crisis_mode_triggered_at:
            return False
        # 🌟 2026-06-10 v23 사장님 신 critical 사상 (= 운영자 우선!):
        # 사장님이 옵션 변경 (tp1, trailing 등) = Redis flag 설정 = 24시간 Crisis 재진입 차단
        # = "운영자가 크라이시스를 해제하고 다른 선택을 했어 = 그러면 그렇게 되어야 해"
        try:
            from app.core.redis_client import get_redis_client
            _redis = get_redis_client()
            if _redis.get(f"crisis_user_override:strategy:{strategy.id}"):
                logger.info(
                    "[risk] Crisis 자동 진입 차단 (사장님 v23 override 활성): strategy=%s",
                    strategy.id,
                )
                return False
        except Exception:
            pass
        # Template 별 크라이시스 임계 결정
        from app.models.strategy_template import StrategyTemplate
        tpl = self.db.get(StrategyTemplate, strategy.strategy_template_id) if strategy.strategy_template_id else None
        threshold = (
            Decimal(str(tpl.crisis_max_loss_threshold))
            if tpl and tpl.crisis_max_loss_threshold is not None
            else CRISIS_MAX_LOSS_THRESHOLD  # global -50
        )
        # -100 이하 = 크라이시스 비활성 (어떤 손실도 이 임계에 도달 불가능 — leveraged ROI 도 -100% 가 사실상 청산)
        from app.core.risk_constants import CRISIS_DISABLED_SENTINEL
        if threshold <= CRISIS_DISABLED_SENTINEL:
            return False
        # 1) Stage 조건: 모든 단계 진입 OR 「💉 포지션 추가」 (ad-hoc) 사용 (v4 안전망)
        total_stages = self._get_total_stages(strategy)
        if (strategy.current_stage or 0) < total_stages:
            # 모든 단계 미진입 → ad-hoc 사용 흔적 확인
            from app.models.order import Order
            from sqlalchemy import select as sa_select
            has_adhoc = self.db.execute(
                sa_select(Order.id).where(
                    Order.strategy_instance_id == strategy.id,
                    Order.stage_no.is_(None),    # ad-hoc 표시
                    Order.purpose == "ENTRY",
                    Order.status == "FILLED",     # 실제 체결된 것만
                ).limit(1)
            ).scalar_one_or_none()
            if not has_adhoc:
                return False
            # ad-hoc 사용함 → stage 조건 완화, max_loss 검사로 진행
        # 2) 누적 최대 손실 임계 이하 도달
        if strategy.max_loss_pct is None:
            return False
        max_loss = Decimal(str(strategy.max_loss_pct))
        if max_loss > threshold:  # 예: threshold -60, max_loss -45 면 -60 미달 → skip
            return False
        return True

    def _maybe_send_sl_progress_alert(self, strategy) -> None:
        """SL 진행률 80% 도달 시 1회 Telegram 알림 (사장님 사상 PR #57: 자본 기준).

        2026-06-03 신설 — PR #64 (전략 인스턴스 카드 SL 시각화) 의 Telegram 보완.
        사장님이 화면 안 봐도 SL 발동 임박 즉시 인지 → 결정 도움.

        계산 (PR #57 사장님 사상 일치):
          SL 한도 = total_capital × sl_pct / 100  (레버리지 무관)
          현재 손실 = realized + unrealized
          진행률 = abs(현재 손실) / SL 한도 × 100  (현재 손실 음수일 때)

        Dedup: Redis 'sl_progress_alerted:{strategy_id}' TTL 1시간.
          - 첫 80% 도달 시 알림 + flag SET
          - 1시간 안 재알림 X (spam 방지)
          - 1시간 후 재계산 — 여전히 80% 면 재알림 (사장님 인지 강화)
          - 진행률 < 50% 회복 시 flag DEL (다음 80% 도달 시 새로 알림)
        """
        try:
            from app.core.redis_client import get_redis_client
            from app.models.strategy_template import StrategyTemplate
            from app.core.risk_constants import DEFAULT_SL_PCT_OF_CAPITAL, PERCENT_DENOMINATOR

            total_capital = Decimal(str(strategy.total_capital or 0))
            if total_capital <= 0:
                return
            current_loss = Decimal(str(strategy.realized_pnl or 0)) + Decimal(str(strategy.unrealized_pnl or 0))
            if current_loss >= 0:
                return  # 이익 중 — 알림 의미 X
            tpl = self.db.get(StrategyTemplate, strategy.strategy_template_id) if strategy.strategy_template_id else None
            sl_pct = (
                Decimal(str(tpl.stop_loss_percent_of_capital))
                if tpl and tpl.stop_loss_percent_of_capital and Decimal(str(tpl.stop_loss_percent_of_capital)) > 0
                else DEFAULT_SL_PCT_OF_CAPITAL
            )
            # 🌟 2026-06-09 사장님 사상 정확: SL = 마진 (= 사장님 자금) × sl_pct
            leverage = Decimal(str(strategy.leverage or 1))
            margin = total_capital / leverage if leverage > 0 else total_capital
            sl_threshold = margin * (sl_pct / PERCENT_DENOMINATOR)
            if sl_threshold <= 0:
                return
            progress_pct = abs(current_loss) / sl_threshold * 100

            try:
                redis = get_redis_client()
            except Exception:
                redis = None
            flag_key = f"sl_progress_alerted:{strategy.id}"

            if progress_pct < 50:
                # 회복 중 — flag 제거 (다음 80% 도달 시 새 알림)
                if redis:
                    try: redis.delete(flag_key)
                    except Exception: pass
                return

            if progress_pct < 80:
                return  # 80% 미달

            # 80% 도달 — dedup 확인
            if redis:
                try:
                    if redis.get(flag_key):
                        return  # 1시간 내 이미 알림
                    redis.setex(flag_key, 3600, "1")
                except Exception:
                    pass

            # 알림 발송 — RiskEvent + Telegram
            remaining_usd = sl_threshold + current_loss  # current_loss 음수
            self.db.add(RiskEvent(
                strategy_instance_id=strategy.id,
                event_type="SL_PROGRESS_80PCT_REACHED",
                severity="WARNING",
                title=f"🚨 SL 발동 임박 — {progress_pct:.0f}% 도달",
                message=(
                    f"{strategy.symbol} {strategy.side} 손실 {current_loss:.2f} USDT / SL 한도 {-sl_threshold:.2f} USDT "
                    f"= 진행률 {progress_pct:.1f}%. 남은 마진 {remaining_usd:.2f} USDT. "
                    f"투자금 {total_capital} USDT × {sl_pct}% (PR #57 사장님 사상, 레버리지 무관). "
                    "긴급 종료 / 증거금 추가 검토 권장."
                ),
                event_payload={
                    "progress_pct": str(progress_pct),
                    "current_loss": str(current_loss),
                    "sl_threshold": str(sl_threshold),
                    "remaining_usd": str(remaining_usd),
                    "total_capital": str(total_capital),
                    "sl_pct": str(sl_pct),
                },
            ))
            self.db.flush()
            try:
                from app.services.notification_service import NotificationService
                NotificationService(self.db).send_system_alert(
                    title=f"🚨 [SL 임박] {strategy.symbol} {strategy.side} — {progress_pct:.0f}% 도달",
                    body=(
                        f"📌 strategy #{strategy.id}\n"
                        f"💰 손실: {current_loss:.2f} USDT (한도 {-sl_threshold:.2f})\n"
                        f"📊 진행률: {progress_pct:.1f}% (남은 {remaining_usd:.2f} USDT)\n"
                        f"🔢 투자금 {total_capital} × {sl_pct}% (레버리지 무관)\n\n"
                        f"⚠️ 옵션:\n"
                        f"  • 💰 증거금 추가 (SL 한도 자동 증가 PR #56)\n"
                        f"  • 💉 포지션 추가 (평단 회복)\n"
                        f"  • 🛑 긴급 종료 (수동 청산)"
                    ),
                )
            except Exception:
                pass
        except Exception as e:
            logger.warning("[sl-progress-alert] strategy=%s failed: %s", strategy.id, e)

    def _maybe_send_loss_threshold_alert(
        self, strategy, prev_max_loss, new_max_loss
    ) -> None:
        """max_loss_pct 가 -50% 임계를 처음 교차한 사이클에 1회 알림.

        prev / new 모두 Decimal 또는 None.
        - prev=None or prev > -50 AND new ≤ -50 → 교차 ✓
        - 이미 교차한 후 (prev ≤ -50) 는 다시 알림 안 함
        - new > -50 이면 미교차 (회복 중)
        """
        if new_max_loss is None:
            return
        new_d = Decimal(str(new_max_loss))
        if new_d > LOSS_ALERT_THRESHOLD:
            return  # 임계 미도달
        # new ≤ -50: 임계 도달. prev 가 None 또는 > -50 인 경우만 첫 교차 → 알림.
        if prev_max_loss is not None:
            try:
                prev_d = Decimal(str(prev_max_loss))
                if prev_d <= LOSS_ALERT_THRESHOLD:
                    return  # 이미 교차한 적 있음 — 재알림 안 함
            except Exception:
                pass

        # 첫 교차 — RiskEvent + Telegram 알림.
        # 2026-05-08 fix (사용자 보고): 「강제 청산 임박」 표현이 오해 유발.
        # 실제 강제 청산은 evaluate_stop_loss 의 가드 「모든 단계 진입 후」 만 발동.
        # 단계 미완료시엔 추가 stage 진입으로 평단가 평균화 기회 먼저 줌.
        # 메시지에 현재 단계 상황 명시해 사용자 이해 돕는다.
        total_stages = self._get_total_stages(strategy)
        cur_stage = strategy.current_stage or 0
        all_entered = cur_stage >= total_stages
        if all_entered:
            sl_status = f"⚠️ 모든 단계 ({cur_stage}/{total_stages}) 진입 완료 — 다음 cycle 에 강제 청산 발동 예정."
        else:
            sl_status = (
                f"📌 현재 {cur_stage}/{total_stages} 단계만 진입 — 강제 청산 미발동 "
                f"(SL 은 모든 단계 진입 후만 발동). 추가 단계 진입으로 평단 회복 기회 대기 중."
            )
        try:
            self.db.add(RiskEvent(
                strategy_instance_id=strategy.id,
                event_type="LOSS_THRESHOLD_50PCT_REACHED",
                severity="WARNING",
                title=f"⚠️ 손실 {LOSS_ALERT_THRESHOLD}% 도달 — 위험 경고",
                message=(
                    f"{strategy.symbol} {strategy.side} ROI {new_d}% — "
                    f"임계 {LOSS_ALERT_THRESHOLD}% 도달. {sl_status} "
                    "증거금 추가 또는 수동 청산 검토 권장."
                ),
                event_payload={
                    "pnl_pct": str(new_d),
                    "threshold_pct": str(LOSS_ALERT_THRESHOLD),
                    "current_stage": cur_stage,
                    "total_stages": total_stages,
                    "all_entered": all_entered,
                },
            ))
            self.db.flush()
        except Exception:
            pass
        try:
            from app.services.notification_service import NotificationService
            NotificationService(self.db).send_loss_threshold_alert(
                strategy_instance_id=strategy.id,
                symbol=strategy.symbol,
                side=strategy.side,
                pnl_pct=str(new_d),
                threshold_pct=str(LOSS_ALERT_THRESHOLD),
                current_stage=cur_stage,
                total_stages=total_stages,
            )
        except Exception:
            pass

    def _enter_crisis_mode(self, strategy) -> None:
        """크라이시스 모드 진입 — 시각 기록 + RiskEvent 생성 + Telegram 알림."""
        strategy.crisis_mode_triggered_at = datetime.now(timezone.utc)
        self.db.add(RiskEvent(
            strategy_instance_id=strategy.id,
            event_type="CRISIS_MODE_TRIGGERED",
            severity="WARNING",
            title="🚨 크라이시스 복구 모드 진입",
            message=f"전 단계 진입 완료 + 누적 최대 손실 {strategy.max_loss_pct}% 도달 (≤ {CRISIS_MAX_LOSS_THRESHOLD}%). TP1 임계가 +5% 로 변경되어 빠른 회복 익절 시작.",
            event_payload={
                "current_stage": strategy.current_stage,
                "max_loss_pct": str(strategy.max_loss_pct),
                "max_profit_pct": str(strategy.max_profit_pct),
            },
        ))
        self.db.flush()
        # Telegram 알림 — 별도 import 로 순환 회피
        try:
            from app.services.notification_service import NotificationService
            NotificationService(self.db).send_crisis_mode_entered(
                strategy_instance_id=strategy.id,
                symbol=strategy.symbol,
                side=strategy.side,
                current_stage=strategy.current_stage,
                max_loss_pct=str(strategy.max_loss_pct),
            )
        except Exception:  # pragma: no cover
            pass

    def _eval_crisis_mode_tp_sl(self, strategy, pnl_ratio: Decimal) -> str | None:
        """크라이시스 복구 모드 TP/SL 평가.

        Stage 1 (첫 TP 미발동):
          - +5% 도달 시 CRISIS_TP1 (25% 청산)
          - 그 외엔 None (정상 모드 SL -50% 룰로 폴스루)

        Stage 2 (첫 TP 발동 후):
          - PnL ≤ -1% → CRISIS_HARD_SL (전량 손절)
          - 피크 ≥ 5% AND 현재 ≤ 피크 -5% → CRISIS_TRAIL_FULL (전량 청산)
          - +10% 이상 → 정상 TP2~5 룰 폴스루
        """
        # Stage 1 — TP1 미발동
        if not strategy.crisis_first_tp_done_at:
            if pnl_ratio >= CRISIS_TP1_THRESHOLD:
                return "CRISIS_TP1"
            return None  # 폴스루 → 정상 모드 SL 검사

        # Stage 2 — TP1 발동 후, 보호 모드 풀가동
        # 피크 PnL 갱신
        prev_peak = Decimal(str(strategy.peak_pnl_pct_after_first_tp)) if strategy.peak_pnl_pct_after_first_tp is not None else pnl_ratio
        new_peak = pnl_ratio if pnl_ratio > prev_peak else prev_peak
        strategy.peak_pnl_pct_after_first_tp = new_peak

        # 우선순위 1 — 빠른 손절 -1% (절대 양보 안 함)
        if pnl_ratio <= CRISIS_HARD_SL_THRESHOLD:
            return "CRISIS_HARD_SL"

        # 우선순위 2 — 트레일링 -5% (피크 대비 -5% 회귀)
        if new_peak >= CRISIS_TP1_THRESHOLD and pnl_ratio <= (new_peak - CRISIS_TRAILING_DROP):
            return "CRISIS_TRAIL_FULL"

        # 우선순위 3 — 폴스루 → 정상 TP2~5 룰 평가
        return None

    def evaluate_stop_loss_crisis_aware(self, strategy_id: int, pnl_ratio: Decimal | None = None) -> bool:
        """크라이시스 Stage 2 (TP1 발동 후) 인 경우 -1% 손절 검사. 그 외엔 기존 -50% 룰 유지.

        호출자는 이 메서드를 evaluate_stop_loss 대신 사용. 기존 evaluate_stop_loss 는
        하위 호환성을 위해 유지.
        """
        strategy = self.strategy_repo.get_strategy(strategy_id)
        if not strategy:
            return False
        # Stage 2 — TP1 발동 후 -1% 손절
        if strategy.crisis_first_tp_done_at and pnl_ratio is not None:
            if pnl_ratio <= CRISIS_HARD_SL_THRESHOLD:
                return True
        # 그 외엔 기존 -50% 룰
        return self.evaluate_stop_loss(strategy_id)

    def compute_short_stage4_trigger_price(self, strategy_id: int, symbol_rule: SymbolRule) -> Decimal:
        strategy = self.strategy_repo.get_strategy(strategy_id)
        if not strategy or strategy.side != "SHORT" or strategy.liquidation_price is None:
            raise ValueError("SHORT strategy or liquidation price missing")
        calculator = StrategyCalculator(symbol_rule)
        return calculator.compute_short_stage4_trigger_from_liquidation(Decimal(str(strategy.liquidation_price)))

    def mark_reentry_ready(self, strategy_id: int) -> None:
        strategy = self.strategy_repo.get_strategy(strategy_id)
        if not strategy:
            raise ValueError("Strategy not found")
        strategy.reentry_ready = True
        strategy.status = "REENTRY_READY"
        self.db.add(RiskEvent(strategy_instance_id=strategy.id, event_type="REENTRY_READY", severity="INFO", title="Strategy switched to reentry ready", message="Stop loss completed, waiting for manual restart", event_payload=None))
        self.db.commit()
