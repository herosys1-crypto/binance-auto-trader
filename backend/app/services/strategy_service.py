from decimal import Decimal
from typing import Any

from app.core.risk_constants import LEGACY_MANUAL_PROFILE, TP1_PCT_DEFAULT
from app.core.strategy_status import TERMINAL_STATUSES
from app.models.strategy_instance import StrategyInstance
from app.models.strategy_stage_plan import StrategyStagePlan
from app.repositories.strategy_repository import StrategyRepository
from app.services.strategy_calculator import StrategyCalculator, SymbolRule

# ═══════════════════════════════════════════════════════════════════════════
# 🎯 Fix 367 (2026-09-11 사장님): 「➕ 새 전략 (기존 방식)」 = 처음 방식.
#   "새전략 기존 방식은 손절없고 단계별 트리거에 다음단계 포지션 진입할수 있게 해주 처음 개발한 것과 그의 동일해
#    tp1 익절은 +25% 부터 포지션진입한 금액의 25%부터 익절 할 수 있게 설정해줘 과거로 돌악가는것과 같아"
#   가족 판정은 아래 순수 함수 하나 — 사람이 화면 모달(POST /strategies → entry_origin=manual_modal)로 만들고,
#   템플릿 트리거가 가격(PRICE_*)이며, capital_management_mode 가 fixed/scheduled(모달이 보내는 두 값)일 때만.
#   OBV 자동(OBV_REVERSE)·자동 워커(entry_origin 없음)·볼밴 분할(split_entry)·v219 사다리(stage_ladder)는 아니다.
# ═══════════════════════════════════════════════════════════════════════════
LEGACY_PRICE_TRIGGER_MODES = ("PRICE_DOWN_PCT", "PRICE_UP_PCT")
LEGACY_CAPITAL_MODES = ("fixed", "scheduled")
LEGACY_STRATEGY_TYPE_PREFIX = "DYNAMIC_"      # 모달·다중심볼·저장 템플릿 = DYNAMIC_LONG/SHORT (터미널 terminal_manual·AUTO_BB·PUMPSPLIT 은 아님)
ENTRY_ORIGIN_MANUAL = "manual_modal"


def legacy_manual_template(trigger_mode, capital_management_mode, strategy_type) -> bool:
    """🎯 Fix 367: 템플릿 + 자본 모드만으로 「기존 방식」인가 — 생성 시와 런타임(stage_trim) 이 같은 판정을 쓴다.
    가격 트리거(PRICE_*, 없으면 PRICE_DOWN_PCT) · fixed/scheduled · strategy_type DYNAMIC_* 셋 다 맞아야 True."""
    if str(trigger_mode or "PRICE_DOWN_PCT").upper() not in LEGACY_PRICE_TRIGGER_MODES:
        return False
    if str(capital_management_mode or "fixed").lower() not in LEGACY_CAPITAL_MODES:
        return False
    return str(strategy_type or "").upper().startswith(LEGACY_STRATEGY_TYPE_PREFIX)


def legacy_manual_family(trigger_mode, capital_management_mode, entry_origin, strategy_type=None) -> bool:
    """🎯 Fix 367: 이 **생성 요청**이 「➕ 새 전략 (기존 방식)」 가족인가 = 사람이 모달로(entry_origin) + legacy_manual_template."""
    if entry_origin != ENTRY_ORIGIN_MANUAL:
        return False
    return legacy_manual_template(trigger_mode, capital_management_mode, strategy_type)


class MarginShortError(ValueError):
    """👥 Fix 597: 생성 때 가용 잔액이 모자람 — 다른 거절과 구별(문구에 기대지 않게). ValueError 라 기존 처리는 그대로."""


class StrategyService:
    def __init__(self, db) -> None:
        self.db = db
        self.repo = StrategyRepository(db)

    @staticmethod
    def _resolve_stages_config(template_model) -> dict[str, Any]:
        """DB 템플릿에서 stages_config 추출. 신규 컬럼 우선, 없으면 구 컬럼에서 변환."""
        if template_model.stages_config:
            return dict(template_model.stages_config)
        # 구 4단계 자동 변환 (마이그레이션이 안 됐던 row 대비)
        return {
            "capitals": [
                template_model.stage1_capital,
                template_model.stage2_capital,
                template_model.stage3_capital,
                template_model.stage4_capital,
            ],
            "trigger_percents": [
                None,
                template_model.stage2_trigger_percent,
                template_model.stage3_trigger_percent,
                None,
            ],
            "last_stage_trigger_mode": template_model.stage4_trigger_mode,
            "last_stage_trigger_percent": template_model.stage4_trigger_percent,
        }

    @staticmethod
    def _normalize_stage_trigger_pcts(payload) -> dict:
        """v131 단계별 개별 트리거 정규화 (사장님 하이브리드!).

        입력 형식 (사장님 payload):
          - None or {} → {} (모두 기본!)
          - {"3": 15, "4": 20} → {"3": 15.0, "4": 20.0}
          - {"3": null} → {} (명시적 default = 저장 X)
          - {"3": "15"} → {"3": 15.0} (문자열 → float)

        검증:
          - key = "2" ~ "10" 만 (1단계 = 없음)
          - value = 0 ~ 100 (또는 null)
        """
        if not payload:
            return {}
        _out: dict = {}
        for k, v in payload.items():
            try:
                _key_int = int(k)
                if _key_int < 2 or _key_int > 10:
                    continue  # 1단계 or 11+ = 무시
                if v is None or v == "":
                    continue  # 명시적 default = 저장 X
                _val = float(v)
                if _val < 0 or _val > 100:
                    continue  # 범위 초과 = 무시
                _out[str(_key_int)] = _val
            except (ValueError, TypeError):
                continue
        return _out

    def calculate_preview(self, *, symbol: str, side: str, start_price: Decimal, strategy_template_id: int, leverage_override: int | None = None):
        template_model = self.repo.get_template(strategy_template_id)
        symbol_model = self.repo.get_symbol(symbol)
        if not template_model or not symbol_model:
            raise ValueError("⚠️ 전략 템플릿 또는 심볼 정보를 찾을 수 없습니다. 운영자에게 문의하세요.")

        symbol_rule = SymbolRule(
            symbol=symbol_model.symbol,
            tick_size=Decimal(symbol_model.tick_size or 0),
            step_size=Decimal(symbol_model.step_size or 0),
            min_qty=Decimal(symbol_model.min_qty or 0),
            price_precision=symbol_model.price_precision or 8,
            quantity_precision=symbol_model.quantity_precision or 8,
        )
        calculator = StrategyCalculator(symbol_rule)
        stages_config = self._resolve_stages_config(template_model)
        # UX #18: leverage_override 가 있으면 그것을, 아니면 템플릿 기본값을 사용.
        effective_leverage = leverage_override if leverage_override is not None else template_model.leverage
        return calculator.calculate_preview(
            symbol=symbol,
            side=side,
            start_price=start_price,
            stages_config=stages_config,
            leverage=effective_leverage,
            total_capital=Decimal(template_model.total_capital),
            tp1_percent=Decimal(template_model.tp1_percent),
            tp2_percent=Decimal(template_model.tp2_percent),
            tp3_percent=Decimal(template_model.tp3_percent),
            stop_loss_percent_of_capital=Decimal(template_model.stop_loss_percent_of_capital),
        )

    def create_strategy_instance(
        self,
        *,
        user_id: int,
        exchange_account_id: int,
        strategy_template_id: int,
        symbol: str,
        side: str,
        start_price: Decimal,
        leverage_override: int | None = None,
        # 🌟 v131 신 (2026-08-09 사장님!): 청산 후 자동 재진입 옵션!
        retry_after_liquidation_enabled: bool | None = False,
        retry_trigger_pct: Decimal | None = None,
        capital_management_mode: str | None = "fixed",
        # 🌟 v131 단계별 개별 트리거 (사장님 하이브리드!)
        retry_stage_trigger_pcts: dict | None = None,
        # 🎯 Fix 367: 누가 만드는가 — API(모달) 는 ENTRY_ORIGIN_MANUAL, 워커는 None. 기존 방식 판정에만 쓴다.
        entry_origin: str | None = None,
        # 👥 Fix 597: True = 가용 잔액 검사 두 곳만 건너뛴다 — 1번이 서브만 진입으로 이어질 때만(부르는 쪽이 이 계정에 주문을 내지 않는다).
        margin_checked_at_entry: bool = False,
    ) -> StrategyInstance:
        template_model = self.repo.get_template(strategy_template_id)
        symbol_model = self.repo.get_symbol(symbol)
        if not template_model or not symbol_model:
            raise ValueError("⚠️ 전략 템플릿 또는 심볼 정보를 찾을 수 없습니다. 운영자에게 문의하세요.")
        # 중복 방지 (Critical): Binance 는 같은 심볼+방향에 대해 통합 포지션으로만 관리.
        # 같은 계정/심볼/방향 활성 전략이 있으면 새 전략 생성을 거부 (TP/SL 충돌, qty 추적 오류 회피).
        # 종료된 상태 (모두 _CLOSED_STATUSES 에 포함) 는 제외 — 새로 시작 가능.
        # 2026-05-03 강화: CLOSED_BY_TP/SL / KILL_SWITCH_TRIGGERED 도 종료 분류 추가.
        # 2026-05-03 PM 좀비 사례 수정: STOPPING 은 "닫는 중" — 거래소 청산이 아직
        # 진행/완료 미확인 상태이므로 closed 가 아닌 "active" 로 봐야 신규 진입 충돌 방지.
        # (이전엔 STOPPING 을 closed 로 분류 → reconcile 청산 완료 직전 race window 에서
        #  신규 strategy 가 같은 symbol+side 로 진입해 거래소 통합 포지션을 두 strategy 가
        #  점유하는 좀비 발생 — #89/#90 LABUSDT 사례)
        from sqlalchemy import select
        # 2026-05-04: 공통 TERMINAL_STATUSES 사용 (이전엔 inline set 이라 admin.py 와 drift).
        # 2026-05-10 (사용자 요청): 같은 심볼+방향 중복 차단을 env 토글로 비활성 가능.
        # ALLOW_DUPLICATE_SYMBOL_STRATEGIES=true 면 차단 skip — 사용자가 위험 감수.
        _CLOSED_STATUSES = TERMINAL_STATUSES
        from app.core.config import settings as _settings_dup
        _allow_dup = getattr(_settings_dup, "allow_duplicate_symbol_strategies", False)
        existing = self.db.execute(
            select(StrategyInstance)
            .where(StrategyInstance.exchange_account_id == exchange_account_id)
            .where(StrategyInstance.symbol == symbol)
            .where(StrategyInstance.side == side)
            .where(StrategyInstance.status.notin_(_CLOSED_STATUSES))
            .where(StrategyInstance.is_archived.is_(False))  # 2026-05-06 C-full
            .order_by(StrategyInstance.id.desc())
            .limit(1)
        ).scalar_one_or_none()
        if existing and not _allow_dup:
            # 2026-05-04 fix: STOPPING 인 경우 사용자가 어떻게 해결할지 명확한 가이드 제공.
            # 2026-05-15 fix (사용자 #57 MLNUSDT 보고): STOPPING 5분 이상 stuck 시
            # 「30초 안에 자동」 안내가 부정확 → 경과 시간 표시 + force-stop endpoint 명시.
            # 2026-05-21 Phase 2 (사장님 요구): MANUAL_CLEANUP_REQUIRED 별도 가이드.
            if existing.status == "MANUAL_CLEANUP_REQUIRED":
                hint = (
                    f"\n\n🆘 전략 #{existing.id} 는 「수동 청산 요청」 상태입니다. "
                    f"이전 청산이 거래소에서 거절돼 사장님이 직접 처리해야 합니다.\n\n"
                    f"💡 해결:\n"
                    f"  1) Binance 거래소 UI 에서 {symbol} {side} 포지션 직접 청산\n"
                    f"  2) 대시보드에서 #{existing.id} 의 「✅ 처리 완료」 클릭 → STOPPED 전환\n"
                    f"  3) 그 후 새 전략 시작 가능\n\n"
                    f"※ 자동 STOPPED 전환 차단된 상태 — 명시적 ack 필수."
                )
            elif existing.status == "STOPPING":
                from datetime import datetime as _dt, timezone as _tz
                stopping_since = existing.stopped_at or existing.updated_at
                elapsed_min = None
                if stopping_since:
                    # sqlite/postgres tz-aware/naive 호환 — naive 면 utc 로 가정.
                    if stopping_since.tzinfo is None:
                        stopping_since = stopping_since.replace(tzinfo=_tz.utc)
                    elapsed_sec = (_dt.now(_tz.utc) - stopping_since).total_seconds()
                    elapsed_min = int(elapsed_sec / 60)
                # 5분 이상이면 stuck 가능성 높음 → force-stop 명시 안내
                if elapsed_min is not None and elapsed_min >= 5:
                    hint = (
                        f"\n\n🚨 전략 #{existing.id} 가 「청산 중」 상태로 {elapsed_min}분째 stuck — "
                        f"reconcile 자동 정리 실패 의심.\n\n"
                        f"💡 해결 (택1):\n"
                        f"  • POST /api/v1/strategies/{existing.id}/force-stop  (DB 만 STOPPED 마킹, 거래소 호출 X)\n"
                        f"  • 거래소에서 직접 잔량/미체결 확인 후 정리\n"
                        f"  • 「📦 보관 보기」 + 🗑 archive 후 재시도\n\n"
                        f"⚠️ force-stop 후 거래소에 잔량 있으면 「⚠️ archive 시 거래소 잔량 의심」 CRITICAL 알림 즉시 발송됩니다 (5-15 fix)."
                    )
                else:
                    elapsed_label = f" ({elapsed_min}분 경과)" if elapsed_min is not None else ""
                    hint = (
                        f"\n\n📌 전략 #{existing.id} 가 「청산 중」 상태{elapsed_label}. "
                        f"reconcile 가 1분~30초마다 자동 정리 시도 중 — 잠시 후 재시도하세요.\n"
                        f"5분 이상 stuck 시 force-stop endpoint 사용 가능."
                    )
            else:
                hint = (
                    "\n\n💡 해결 (택1):"
                    "\n  • 「⏸ 정지」 또는 「🛑 긴급 종료」 로 기존 전략 닫은 후 다시 시작"
                    "\n  • 다른 심볼/방향으로 진행"
                    "\n  • 차단 자체 해제 — .env 에 ALLOW_DUPLICATE_SYMBOL_STRATEGIES=true (위험 감수)"
                )
            raise ValueError(
                f"⚠️ {symbol} {side} 전략이 이미 진행 중입니다 (#{existing.id}). "
                f"Binance 는 한 종목/방향에 하나의 통합 포지션만 허용합니다. 중복 시 익절/손절이 충돌해 손실 위험이 큽니다."
                + hint
            )
        # 잔액/마진 사전 안전 체크 (2026-05-03 강화):
        # 1) 가용 잔액 < 필요 마진 → 거부 (자본 부족)
        # 2) 마진 비율 > 80% → 거부 (청산 위험)
        # 3) 거래소 API 호출 실패 → 거부 (안전 우선, 이전엔 silent skip 이라 문제)
        # 4) 동시 활성 전략 수 한도 (configurable, 안전장치)
        # 마진 = total_capital / 실효 leverage (override 가 있으면 그것 사용)
        from app.integrations.binance.client import BinanceClient
        from app.core.crypto import decrypt_text
        from app.models.exchange_account import ExchangeAccount as _EA
        from app.services.account_kill_switch_service import AccountKillSwitchService
        from decimal import Decimal as D
        import logging
        _logger = logging.getLogger(__name__)

        # 0) Kill switch 사전 체크 (2026-05-04 fix):
        # 이전엔 start_stage1 단계에서만 체크 → strategy DB row 가 만들어진 후 차단되어
        # WAITING 상태 잔재 발생. 이제 create 시점에 차단해 DB 깨끗.
        if AccountKillSwitchService(self.db).is_enabled(exchange_account_id):
            raise ValueError(
                f"🔒 거래소 계정 #{exchange_account_id} 의 Kill-Switch 가 활성화돼 신규 거래가 차단됐습니다.\n\n"
                "💡 해결: 대시보드 상단의 빨간 배너에서 「🔓 해제」 버튼을 클릭한 후 다시 시도하세요. "
                "(보통 일일 손실 한도 도달 시 자동 발동됩니다.)"
            )

        # 실효 leverage 산출 (이후 여러 가드에서 공통 사용).
        from app.core.config import settings as _settings
        effective_lev_check = leverage_override if leverage_override is not None else (template_model.leverage or 1)

        # 0-Z) 레버리지 상한 (MAINNET-CHECKLIST 3-4, 2026-05-07).
        # Binance API 는 최대 125x 까지 허용하지만 청산 위험 큼. settings.max_leverage 양수면 가드.
        max_lev = _settings.max_leverage
        if max_lev and max_lev > 0:
            if effective_lev_check > max_lev:
                raise ValueError(
                    f"⚠️ 레버리지가 너무 높습니다: {effective_lev_check}x (한도 {max_lev}x).\n\n"
                    f"💡 해결: 「레버리지」 입력값을 {max_lev}x 이하로 낮춰주세요. "
                    "높은 레버리지는 작은 가격 변동에도 강제 청산될 위험이 큽니다."
                )

        # 0-A) 심볼 화이트리스트 (MAINNET-CHECKLIST 3-3, 2026-05-07).
        # 2-단계 검사: env 에 list 있고 + DB toggle 가 enabled (또는 env 만 있고 toggle 없으면 default ON).
        # 운영자가 UI 체크박스로 .env 재시작 없이 on/off 가능 (system_settings.whitelist_enabled).
        allowed = _settings.allowed_symbols_set
        if allowed:
            from app.services.system_settings_service import SystemSettingsService
            wl_enabled = SystemSettingsService(self.db).is_whitelist_enabled(
                default_from_env=True  # env 에 값 있으면 default ON
            )
            if wl_enabled and symbol.upper() not in allowed:
                allowed_str = ", ".join(sorted(allowed))
                raise ValueError(
                    f"🚫 심볼 「{symbol}」 는 현재 허용되지 않습니다.\n\n"
                    f"📋 허용 심볼: {allowed_str}\n\n"
                    "💡 해결 (택1):\n"
                    f"  • 위 심볼 중 하나로 변경 (예: {sorted(allowed)[0]})\n"
                    "  • 「💼 계정」 모달의 「🔒 심볼 화이트리스트 적용」 체크 해제 (모든 심볼 허용)"
                )

        # 0-B) 동시 활성 strategy 수 한도 (계정당). 환경변수로 조정 가능.
        # 거래소 API rate limit 보호 + 모니터링 단순화. 권장: mainnet 초기 3~5개.
        max_concurrent = max(1, _settings.max_concurrent_strategies_per_account)
        active_count = self.db.execute(
            select(StrategyInstance)
            .where(StrategyInstance.exchange_account_id == exchange_account_id)
            .where(StrategyInstance.status.notin_(_CLOSED_STATUSES))
        ).all()
        if len(active_count) >= max_concurrent:
            raise ValueError(
                f"⚠️ 이 거래소 계정에 이미 진행 중인 전략이 {len(active_count)}개 — 동시 운영 한도 ({max_concurrent}개) 입니다.\n\n"
                "💡 해결: 활성 전략 중 하나를 「⏸ 정지」 또는 「🛑 긴급 종료」 한 후 다시 시도하세요."
            )

        # 🎯 Fix 376 (2026-09-17 사장님 「실매매 워커에도 차트 게이트 적용해줘」): 자동 전략은 차트 자리일 때만 만든다.
        #   가족별 <가족>_chart_gate (기본 on) · 사람 전략·규칙 가족 제외 · 자동매매 중단 중이면 판정 생략(아래 Fix 371 이 막는다).
        #   계좌 조회(get_account 무게 5)·미리보기 **앞** — 막힐 시도가 매 사이클 계좌를 조회하지 않게 (반박 검증 9/17 #4).
        #   하루 최대(advisory lock) 보다도 앞 = 봉 조회 동안 DB 잠금을 쥐지 않는다.
        from app.services.chart_gate_live import check as _chart_gate376
        _chart_gate376(self.db, strategy_type=getattr(template_model, "strategy_type", None),
                       template_name=getattr(template_model, "name", None), entry_origin=entry_origin,
                       symbol=symbol, side=side, exchange_account_id=exchange_account_id)
        # 📊 Fix 380 (2026-09-19 사장님 「볼밴전략도 적극적으로 적용해줘」): 볼밴 계열 5 가족만 세력 CCI 방향 게이트
        #   (기본 shadow = 판정만 기록 · on 이면 방향 반대일 때 만들지 않음 · 사람 전략·다른 계열은 보지 않는다)
        from app.services.force_cci_gate import check as _force_cci380
        _force_cci380(self.db, strategy_type=getattr(template_model, "strategy_type", None),
                      template_name=getattr(template_model, "name", None), entry_origin=entry_origin,
                      symbol=symbol, side=side, exchange_account_id=exchange_account_id)
        # ⛔ Fix 384 (2026-09-19 사장님 「자동은 적게벌어도 벌어야」): 가족별 손실 차단기 — 최근 7일 실현 합 < −30 이면
        #   그 가족의 새 전략을 막고 사장님이 관제실에서 풀 때까지 유지 (사람 전략·중단 중 = 보지 않음)
        from app.services.family_loss_breaker import check as _loss_breaker384
        _loss_breaker384(self.db, strategy_type=getattr(template_model, "strategy_type", None),
                         template_name=getattr(template_model, "name", None), entry_origin=entry_origin,
                         symbol=symbol, side=side)
        ex_account = self.db.get(_EA, exchange_account_id)
        if not ex_account:
            raise ValueError(
                f"⚠️ 거래소 계정 #{exchange_account_id} 를 찾을 수 없습니다.\n\n"
                "💡 해결: 「💼 계정」 모달에서 등록된 계정을 확인하세요."
            )

        try:
            client = BinanceClient(
                api_key=decrypt_text(ex_account.api_key_enc),
                api_secret=decrypt_text(ex_account.api_secret_enc),
                is_testnet=ex_account.is_testnet,
            )
            acct = client.get_account()
        except Exception as e:
            # 안전 우선: 거래소 API 호출 실패 시 차단 (이전 silent skip → 사고 가능성)
            _logger.error("balance pre-check Binance call failed: %s", e)
            raise ValueError(
                f"⚠️ 거래소 (Binance) 와 통신 실패 — 안전을 위해 신규 전략 생성을 차단했습니다.\n\n"
                f"📋 상세: {e}\n\n"
                "💡 해결:\n"
                "  • 잠시 후 다시 시도\n"
                "  • API 키 만료/IP 변경 여부 확인 (「💼 계정」 → 「🔑 키 변경」)\n"
                "  • Binance 거래소 상태 페이지 확인"
            )

        # 거래소 실 포지션 사전 체크 (2026-05-03 강화):
        # DB status race 시 (예: STAGE1_OPEN_PENDING → REENTRY_READY 일시 전환 → 다시 active)
        # 같은 (symbol, position_side) 의 거래소 실 포지션이 있으면 중복 차단.
        # Binance hedge mode 의 통합 포지션 보호 — 가장 강력한 마지막 방어선.
        try:
            positions = acct.get("positions") or []
            for p in positions:
                if (
                    p.get("symbol") == symbol
                    and p.get("positionSide") == side
                    and abs(D(str(p.get("positionAmt", "0")))) > 0
                ):
                    raise ValueError(
                        f"⚠️ Binance 거래소에 {symbol} {side} 포지션 {p.get('positionAmt')} 가 이미 있습니다.\n\n"
                        "📌 우리 시스템에 활성 전략이 없어도, 거래소에 잔재 포지션이 있으면 중복 위험으로 차단됩니다.\n\n"
                        "💡 해결: Binance 웹 또는 앱에서 해당 포지션을 직접 정리한 후 다시 시도하세요."
                    )
        except ValueError:
            raise
        except Exception as e:
            _logger.warning("exchange position pre-check failed (proceeding): %s", e)

        available = D(str(acct.get("availableBalance", "0")))
        total_margin = D(str(acct.get("totalMarginBalance", "0")))
        total_maint = D(str(acct.get("totalMaintMargin", "0")))

        # 실효 레버리지 = leverage_override 우선 (없으면 template default)
        effective_lev = D(str(leverage_override)) if leverage_override else D(str(template_model.leverage or 1))
        if effective_lev <= 0:
            effective_lev = D("1")
        required_margin = (D(str(template_model.total_capital)) / effective_lev).quantize(D("0.01"))

        # 2026-05-11 (사용자 요청): 단계별 추가 증거금 합도 잔액 필요량에 포함.
        # stages_config.additional_margins 가 있으면 그 합을 required_margin 에 더함.
        # 진입 시점에 entry 마진 + 추가 증거금 모두 잠겨야 하므로.
        cfg_dict = template_model.stages_config or {}
        add_margins_raw = cfg_dict.get("additional_margins") or []
        try:
            additional_margin_sum = sum(
                (D(str(m)) for m in add_margins_raw if m and D(str(m)) > 0),
                D("0"),
            )
        except Exception:
            additional_margin_sum = D("0")
        required_margin_total = (required_margin + additional_margin_sum).quantize(D("0.01"))

        # 0-C) 전체 계획자본 예약 체크 (2026-05-19 사용자 요청 + 2026-06-01 자본 기준 강화).
        # 문제: availableBalance 는 「이미 진입한 단계」 마진만 반영. 기존 활성
        # 전략들의 미래 단계(미진입 2~N)는 미반영 → 생성 시점엔 잔액 넉넉해
        # 보여 다수 전략이 다 통과 → 나중 단계 트리거 누적 → Binance -2019.
        #
        # 2026-06-01 사장님 핵심 사상 강화: "거래소 잔액 기준으로 모든게 운영되어야 해.
        # 증거금 추가도, 포지션 추가도, 다음단계 진입도, 전략 세울 때 모든 걸 잔액 기준."
        # → 마진 기준 (capital/leverage) 이 아닌 「자본 절대값」 기준으로 검증 (더 엄격).
        # 효과: 레버리지 효과로 잔액 시뮬레이션 큰 영향 X. 사장님 자본 100% 보호.
        # 화면 「예약 X USDT」 표시 (exchange_accounts.py 의 reserved_for_strategies) 와
        # 동일한 기준 → UI 와 검증 일치.
        from app.models.strategy_template import StrategyTemplate as _ST
        from app.models.strategy_stage_plan import StrategyStagePlan as _SSP
        _active_rows = self.db.execute(
            select(StrategyInstance, _ST)
            .join(_ST, StrategyInstance.strategy_template_id == _ST.id)
            .where(StrategyInstance.exchange_account_id == exchange_account_id)
            .where(StrategyInstance.status.notin_(_CLOSED_STATUSES))
            .where(StrategyInstance.is_archived.is_(False))
        ).all()
        # 🚨 2026-06-09 사장님 critical silent bug fix v2:
        # 사장님 명시: "1000 입력 = 마진 500 = 사장님 자금. wallet 와 비교 = 마진 단위!"
        # = wallet validation = 자본 합 (notional) X = 마진 합 (= 자본 / leverage)
        #
        # 옛 v1 (잘못): existing_capital_reserved = stage_plans 합 (notional)
        # = 자본 3000 vs wallet 5500 = 단위 불일치 silent bug
        #
        # 신 v2 (정확): existing_margin_reserved = (stage_plans / leverage) 합 (margin)
        # = 마진 1500 + 신 마진 300 = 1800 vs wallet 5500 = 통과! ✅
        # = 사장님 자본 보호 = wallet 단위 일관성
        existing_margin_reserved = D("0")
        # stage_plans 일괄 조회 (= N+1 회피)
        _strategy_ids = [_si.id for _si, _ in _active_rows]
        _plans_sum_by_strategy: dict[int, D] = {}
        if _strategy_ids:
            _all_plans = self.db.execute(
                select(_SSP)
                .where(_SSP.strategy_instance_id.in_(_strategy_ids))
                .where(_SSP.is_enabled.is_(True))
            ).scalars().all()
            # 🧾 Fix 344 (2026-09-04 사장님 ③-a): 사다리(stage_ladder)의 미진입 단계는
            #   예약에서 뺀다 — capital_calculator.ladder_reserves_untriggered 와 같은 규칙
            #   (생성 시 검사와 워커 검사가 서로 다른 답을 내면 안 된다).
            from app.services.capital_calculator import ladder_reserves_untriggered as _lru
            _si_by_id = {_si.id: _si for _si, _ in _active_rows}
            for _p in _all_plans:
                _owner = _si_by_id.get(_p.strategy_instance_id)
                if (_owner is not None
                        and not bool(getattr(_p, "is_triggered", False))
                        and not _lru(self.db, _owner)):
                    continue
                prev = _plans_sum_by_strategy.get(_p.strategy_instance_id, D("0"))
                _plans_sum_by_strategy[_p.strategy_instance_id] = (
                    prev + D(str(_p.planned_capital or 0))
                )
        for _si, _st in _active_rows:
            # 1순위: stage_plans 합 (= 사장님 본인 데이터, 영구)
            _capital = _plans_sum_by_strategy.get(_si.id, D("0"))
            if _capital <= 0:
                # 2순위: template.stages_config.capitals 합
                if _st.stages_config and isinstance(_st.stages_config, dict):
                    _capitals = _st.stages_config.get("capitals") or []
                    for _c in _capitals:
                        if _c is None:
                            continue
                        try:
                            _capital += D(str(_c))
                        except Exception:
                            continue
            if _capital <= 0:
                # 3순위: total_capital (= legacy)
                _capital = D(str(_st.total_capital or 0))
            # 🌟 마진 단위 변환 (= 사장님 사상: wallet 와 같은 단위)
            _lev = D(str(_st.leverage or _si.leverage or 1))
            _margin = _capital / _lev if _lev > 0 else _capital
            existing_margin_reserved += _margin
        existing_capital_reserved = existing_margin_reserved.quantize(D("0.01"))
        total_wallet = D(str(
            acct.get("totalWalletBalance")
            or acct.get("totalMarginBalance", "0")
        ))
        # 🌟 2026-06-09 사장님 사상 정확: 신 strategy 자본 = 마진 단위로 변환
        new_capital_notional = D(str(template_model.total_capital or 0))
        new_margin = (new_capital_notional / D(str(effective_lev or 1))).quantize(D("0.01"))
        projected_capital_total = (existing_capital_reserved + new_margin).quantize(D("0.01"))
        # 🌟 2026-06-09 v17 Phase 3: 단일 진실 모듈 사용 (= 사장님 헌법 6번)
        from app.services.capital_calculator import calc_wallet_limit
        wallet_limit_130 = calc_wallet_limit(total_wallet).quantize(D("0.01"))
        # 🌟 2026-08-06 v130 사장님 신 요구:
        #   OBV_REVERSE 모드 = 130% 검증 완화 (신규 전략만)!
        #   이유: 신 로직 = 각 단계마다 손절 후 재진입 = 누적 X!
        #   기존 활성 전략 마진은 여전히 계산에 포함 (안전!)
        _trigger_mode_check = getattr(template_model, "trigger_mode", "PRICE_DOWN_PCT")
        _skip_130 = (_trigger_mode_check == "OBV_REVERSE")
        if not _skip_130 and total_wallet > 0 and projected_capital_total > wallet_limit_130:
            raise ValueError(
                f"💰 마진 예약 130% 초과 — 사장님 안전 사상.\n\n"
                f"📌 계산 (마진 = 사장님 자금 = 자본 / 레버리지):\n"
                f"  • 기존 활성 전략 {len(_active_rows)}개 마진 합 = {existing_capital_reserved:.2f} USDT\n"
                f"  • + 신규 전략 마진 = {new_margin:.2f} USDT (자본 {new_capital_notional:.2f} / {effective_lev}x)\n"
                f"  • = 총 마진 {projected_capital_total:.2f} USDT  >  130% 한도 {wallet_limit_130:.2f} USDT\n"
                f"     (지갑 잔액 {total_wallet:.2f} × 1.30 = 130% 마진 한도)\n\n"
                f"📖 의미: 사장님 신 정책 (2026-06-09):\n"
                f"  • 전체 마진 합 ≤ wallet × 130% = 신 전략 세팅 가능\n"
                f"  • 부족한 30% = 모든 strategy 진입 완료 시 = 「💉 포지션 추가」/증거금 자동 차단\n"
                f"  • = 사장님 자율 + 신축적 운영 (= 옛 100% 보다 30% 더 자유)\n\n"
                "💡 해결 (택1):\n"
                "  • 활성 전략 일부 정리 (포지션 청산) — 예약 마진 회수\n"
                "  • 거래소 USDT 입금\n"
                "  • 신규 전략의 단계별 자본 축소 (전체 합이 가용 잔액 이내)"
            )

        # 1) 가용 잔액 체크 (entry 마진 + 추가 증거금 합)
        # 🌟 2026-08-06 v130 사장님: OBV 모드 = 1단계 마진만 검증!
        if _trigger_mode_check == "OBV_REVERSE":
            # 1단계 자본 = 마진 (v107)
            # 🚨 v130 fix: None 방어! (additional_margins = [None, None] 시 500!)
            def _safe_dec(val):
                if val is None or val == "":
                    return D("0")
                try:
                    return D(str(val))
                except Exception:
                    return D("0")
            _stages = getattr(template_model, "stages_config", {}) or {}
            _caps = _stages.get("capitals") or [0]
            _adds = _stages.get("additional_margins") or [0]
            _first_cap = _safe_dec(_caps[0] if _caps else 0)
            _first_add_m = _safe_dec(_adds[0] if _adds else 0)
            _first_margin_total = _first_cap + _first_add_m
            if _first_margin_total > available:
                raise ValueError(
                    f"💰 1단계 마진 부족 — 필요 {_first_margin_total:.2f} USDT > 가용 {available:.2f} USDT\n\n"
                    f"📊 신 OBV 모드 = 1단계만 검증! (2단계+ = 각 진입 시 실시간 검증!)\n"
                    f"💡 해결: 1단계 자본을 가용 잔액 이내로!"
                )
        elif required_margin_total > available and not margin_checked_at_entry:
            raise MarginShortError(
                f"💰 잔액 부족 — 필요한 마진 {required_margin_total:.2f} USDT > 가용 잔액 {available:.2f} USDT\n\n"
                f"📌 계산: 자본 {template_model.total_capital} USDT ÷ 레버리지 {effective_lev}x = entry 마진 {required_margin:.2f}\n"
                f"        + 단계별 추가 증거금 합 {additional_margin_sum:.2f} USDT\n"
                f"        = 총 필요 마진 {required_margin_total:.2f}\n\n"
                "💡 해결 (택1):\n"
                "  • Binance 거래소에 USDT 추가 입금\n"
                "  • 자본 또는 단계별 추가 증거금을 줄여 다시 시도\n"
                "  • 레버리지를 높여 entry 마진 감소 (단, 청산 위험 ↑)"
            )

        # 1-Z) 청산가 안전 거리 가드 (MAINNET-CHECKLIST 3-5, 2026-05-07).
        # 진입 직후 추정 청산가까지의 거리가 너무 가까우면 거부 (작은 가격 변동에 강제 청산 위험).
        # 추정 공식 (Isolated, conservative): SHORT: liq = entry × (1 + (1-mmr)/lev) | LONG: × (1 - ...)
        # mmr (maintenance margin ratio) = 0.5% (작은 포지션, 보수적).
        min_liq_dist = _settings.min_liquidation_distance_pct
        if min_liq_dist and min_liq_dist > 0:
            from decimal import Decimal as _D
            mmr = _D("0.005")
            lev_d = _D(str(effective_lev_check)) if effective_lev_check else _D("1")
            distance_pct_est = ((_D("1") - mmr) / lev_d * _D("100")).quantize(_D("0.01"))
            if distance_pct_est < _D(str(min_liq_dist)):
                raise ValueError(
                    f"⚠️ 청산가가 너무 가까워 위험합니다.\n\n"
                    f"📌 레버리지 {effective_lev_check}x 일 때 진입가에서 약 {distance_pct_est}% 만 움직여도 강제 청산. "
                    f"운영 정책상 최소 {min_liq_dist}% 이상 거리가 필요합니다.\n\n"
                    "💡 해결: 「레버리지」 를 낮춰주세요. (예: 5x → 거리 ≈ 19.9%, 10x → ≈ 9.95%)"
                )

        # 1-A) 단일 strategy 자본 상한 % — 사용자 요청으로 정책 비활성 (2026-05-10).
        # 이전엔 settings.max_strategy_capital_pct_of_balance 가 set 되면 잔액의 N%
        # 초과 시 거부 (mainnet 안전 가드). 사용자 의사결정으로 100% 까지 허용:
        # max_pct >= 100 일 때만 검증. 그 외 (None / 0 / 음수 / 100 미만) 모두 통과.
        # 즉 .env 의 어떤 설정이든 자동으로 비활성. 100% 까지 자본 집중 가능.
        # 🌟 2026-08-06 v130 사장님 신 요구:
        #   OBV_REVERSE 모드 = 자본 초과 검증 완화!
        #   이유: 신 로직 = 손절 후 = 각 단계마다 재진입 = 누적 진입 X!
        #   = 각 단계 = 그 때 잔액에서 가능하면 OK = 세팅 시 검증 X!
        #   실 진입 시 = preflight (Binance availableBalance) = 여전히 안전!
        _trigger_mode = getattr(template_model, "trigger_mode", "PRICE_DOWN_PCT")
        max_pct = _settings.max_strategy_capital_pct_of_balance
        if _trigger_mode == "OBV_REVERSE":
            # OBV 모드 = 완화 = 1단계 자본만 검증 (즉시 진입!)
            # 🚨 v130 fix: None 방어!
            def _safe_dec_a(val):
                if val is None or val == "":
                    return D("0")
                try:
                    return D(str(val))
                except Exception:
                    return D("0")
            _stages = getattr(template_model, "stages_config", {}) or {}
            _capitals = _stages.get("capitals") or [0]
            _first_cap = _safe_dec_a(_capitals[0] if _capitals else 0)
            if max_pct and max_pct >= 100 and available > 0 and _first_cap > 0:
                _first_margin = _first_cap  # v107: capital = margin
                if _first_margin > available:
                    raise ValueError(
                        f"💰 1단계 자본이 가용 잔액 ({available:.2f} USDT) 을 초과합니다 — {_first_margin:.2f} USDT.\n\n"
                        f"📊 신 OBV 모드 = 1단계만 검증! (2단계+ = 각 진입 시 preflight = 안전!)\n"
                        f"💡 해결: 1단계 자본을 가용 잔액 이내로!"
                    )
        elif max_pct and max_pct >= 100 and available > 0 and not margin_checked_at_entry:
            cap_limit = (available * D(str(max_pct)) / D("100")).quantize(D("0.01"))
            tpl_cap = D(str(template_model.total_capital))
            if tpl_cap > cap_limit:
                raise MarginShortError(
                    f"💰 한 전략의 자본이 가용 잔액 ({available:.2f} USDT) 을 초과합니다 — {tpl_cap:.2f} USDT.\n\n"
                    "💡 해결: 자본을 가용 잔액 이내로 줄이거나 거래소 입금하세요."
                )

        # 2) 마진 비율 한도 (현재 + 새 전략 후 예상)
        if total_margin > 0:
            current_ratio_pct = (total_maint / total_margin * 100).quantize(D("0.01"))
            # 청산 위험 차단: 현재 비율이 이미 80% 넘으면 신규 진입 거부
            MAX_MARGIN_RATIO_PCT = D("80")
            if current_ratio_pct > MAX_MARGIN_RATIO_PCT:
                raise ValueError(
                    f"⚠️ 거래소 마진 사용율이 {current_ratio_pct}% 로 청산 위험 영역 ({MAX_MARGIN_RATIO_PCT}% 한도) 입니다.\n\n"
                    "📌 이미 보유한 포지션이 청산가에 가까워 신규 진입을 차단했습니다.\n\n"
                    "💡 해결 (택1):\n"
                    "  • Binance 에서 일부 포지션 정리\n"
                    "  • USDT 추가 입금으로 마진 여유 확보"
                )
        preview = self.calculate_preview(symbol=symbol, side=side, start_price=start_price, strategy_template_id=strategy_template_id, leverage_override=leverage_override)
        # 🌟 default (v130 → v147 → v166 → Fix 362):
        #   tp1_pct_override = TP1_PCT_DEFAULT (v147 사장님 지시로 25 → 15!)
        #   force_sl_enabled_override = True + force_sl_roi_override = 설정 force_sl_roi_new_default (기본 **25**)
        #   v166 사장님 지시 (2026-08-16): -15% → -5% / 🎯 Fix 362 (2026-09-08 사장님): "새전략은 -25% 손실이면 청산" → 25
        from app.services.system_settings_service import SystemSettingsService as _SS362
        _new_force_sl_roi = _SS362(self.db).get_new_strategy_force_sl_roi()
        # 🎯 Fix 367 (2026-09-11 사장님): 「➕ 새 전략 (기존 방식)」은 처음 방식 — TP1 +25% · 강제손절 없음.
        #   판정 = legacy_manual_family (모듈 함수). OBV 자동·자동 워커는 위 Fix 362 기본(TP1 15 / −25) 그대로.
        _is_legacy367 = legacy_manual_family(
            getattr(template_model, "trigger_mode", "PRICE_DOWN_PCT"), capital_management_mode, entry_origin,
            getattr(template_model, "strategy_type", None),
        )
        if _is_legacy367:
            _tp1_default, _fs_on_default, _fs_roi_default = _SS362(self.db).get_legacy_ladder_defaults()
        else:
            _tp1_default, _fs_on_default, _fs_roi_default = TP1_PCT_DEFAULT, True, _new_force_sl_roi
        # Fix 367c: 커밋 뒤 lazy-load 를 피하려 로그·경고에 쓸 값은 지금 캡처한다 (템플릿 TP1 청산 비율 = 모달 값)
        _tpl_tp1_qty367 = getattr(template_model, "tp1_qty_ratio", None)
        _qty_ref367 = _SS362(self.db).get_legacy_ladder_tp1_qty_ratio() if _is_legacy367 else None
        # 🔀 Fix 369 (2026-09-13 사장님 「기존 방식 / OBV 자동 완전 분리」): 두 가족 **모두** 생성 시 표식을 찍는다.
        #   OBV 자동(템플릿 OBV_REVERSE — 모달 · 관리 재진입 복제)은 'obv_auto'. 런타임 판정은 strategy_family.family_of 하나.
        from app.core.risk_constants import OBV_AUTO_PROFILE as _OBV_PROFILE369
        _entry_profile369 = (
            LEGACY_MANUAL_PROFILE if _is_legacy367
            else (_OBV_PROFILE369 if str(getattr(template_model, "trigger_mode", "") or "").upper() == "OBV_REVERSE" else None)
        )
        # ⛔ Fix 371 (2026-09-14 사장님 「새전략 기본방식과 새전략 obv 자동만 … 수동으로 전략을 만들수 있게 남기고 모든 자동매매 중단」):
        #   중단 중(auto_trading_halt, 행 없음 = 중단)에는 화면 모달 생성(entry_origin=manual_modal) + 가족 기존 방식·OBV 자동만 통과한다.
        from app.services.auto_trading_halt import check_create as _halt_create371
        _halt_create371(self.db, entry_origin=entry_origin, entry_profile=_entry_profile369)
        # 🗓 가족별 하루 최대 진입 (2026-09-15 사장님 「모두 일최대 1개 · 각각 일 최대 제한수를 정할수 있게」):
        #   자동 생성만 센다 (모달·빠른 진입 제외). 한도가 찼으면 인스턴스를 만들지 않는다. 판정 = auto_family_registry.
        from app.services.auto_family_registry import check as _daily_check
        _daily_check(self.db, strategy_type=getattr(template_model, "strategy_type", None),
                     template_name=getattr(template_model, "name", None), entry_origin=entry_origin, where="전략 생성", lock=True)
        instance = StrategyInstance(
            user_id=user_id,
            exchange_account_id=exchange_account_id,
            strategy_template_id=strategy_template_id,
            symbol_id=symbol_model.id,
            symbol=symbol,
            side=side,
            start_price=start_price,
            leverage=preview.leverage,
            total_capital=template_model.total_capital,
            status="WAITING",
            tp1_pct_override=_tp1_default,  # v147: 15% (사장님 지시) / Fix 367 기존 방식 = 25
            force_sl_enabled_override=_fs_on_default,  # 강제 SL ON! / Fix 367 기존 방식 = 끔
            force_sl_roi_override=_fs_roi_default,  # Fix 362: 기본 -25% (설정 force_sl_roi_new_default), 옛 v166 = 5 / Fix 367 기존 방식 = 0
            entry_profile=_entry_profile369,  # Fix 367c 기존 방식 표식 + Fix 369 OBV 자동 표식 (런타임 판정 = strategy_family.family_of)
            entry_origin=(entry_origin or None),  # ⛔ Fix 371 (alembic 0040): 누가 만들었나 — 모달 = manual_modal, 워커 = NULL (중단 게이트가 이 값만 본다)
            # 🌟 v131 신 (2026-08-09 사장님!): 청산 후 자동 재진입 옵션 저장!
            retry_after_liquidation_enabled=bool(retry_after_liquidation_enabled),
            retry_trigger_pct=D(str(retry_trigger_pct)) if retry_trigger_pct is not None else D("10"),
            capital_management_mode=(capital_management_mode or "fixed"),
            # 🌟 v131 단계별 개별 트리거 (사장님 하이브리드!)
            # 예: {"3": 15, "4": 20} → 3/4단계만 개별!
            # 정규화: 문자열 키 + Decimal → float 변환 (JSONB!)
            retry_stage_trigger_pcts=self._normalize_stage_trigger_pcts(retry_stage_trigger_pcts),
        )
        self.repo.create_strategy_instance(instance)
        plans = [StrategyStagePlan(
            strategy_instance_id=instance.id,
            stage_no=s.stage_no,
            side=side,
            trigger_mode=s.trigger_mode,
            trigger_percent=s.trigger_percent,
            trigger_price=s.trigger_price,
            planned_capital=s.planned_capital,
            planned_qty=s.planned_qty,
            # 2026-05-11 (사용자 요청): 단계별 추가 증거금 — preview 에서 전달받음
            additional_margin_usdt=s.additional_margin_usdt,
        ) for s in preview.stages]
        self.repo.create_stage_plans(plans)
        self.db.commit()
        self.db.refresh(instance)
        if _is_legacy367:
            import logging
            _log367 = logging.getLogger(__name__)
            _log367.info(
                "[Fix367] 기존 방식 새 전략 #%s %s %s — 처음 방식: TP1 +%s%% · 강제손절 %s · 템플릿 TP1 청산 %s%% (entry_profile=%s)",
                instance.id, symbol, side, _tp1_default,
                ("없음" if not _fs_on_default else f"-{_fs_roi_default}%"),
                _tpl_tp1_qty367, LEGACY_MANUAL_PROFILE,
            )
            try:
                if _tpl_tp1_qty367 is None or Decimal(str(_tpl_tp1_qty367)) != Decimal(str(_qty_ref367)):
                    _log367.warning(
                        "[Fix367] ⚠ #%s 템플릿 TP1 청산 비율 %s%% ≠ 기준 %s%% (설정 legacy_ladder_tp1_qty_ratio) — 모달 값 그대로 둔다",
                        instance.id, _tpl_tp1_qty367, _qty_ref367,
                    )
            except Exception:  # noqa: BLE001
                pass
        return instance
