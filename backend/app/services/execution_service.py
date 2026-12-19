import logging
import re
import time
from decimal import Decimal, InvalidOperation
from uuid import uuid4
from app.core.redis_client import get_redis_client
from app.core.redis_lock import redis_lock, RedisLockError
from app.core.strategy_status import MANUAL_CLEANUP_REQUIRED
from app.integrations.binance.client import BinanceClient
from app.integrations.binance.futures_trade import BinanceFuturesTradeClient
from app.integrations.binance.execution.router import ExecutionAdapterRouter
from app.integrations.binance.execution.plain_order_adapter import PlainOrderAdapter
from app.models.order import Order
from app.models.risk_event import RiskEvent
from app.repositories.order_repository import OrderRepository
from app.repositories.strategy_repository import StrategyRepository
from app.services.account_kill_switch_service import AccountKillSwitchService
from app.services import auto_trading_halt as _halt371   # ⛔ Fix 371: 자동매매 중단 게이트 (사람이 모달로 만든 전략만 주문)
from app.core.sentry import capture_strategy_event

# 2026-05-21 Phase 2 (#77/#78 사후 사장님 요구):
# emergency_close 주문 발송 후 거래소가 실제로 포지션을 감소시켰는지 검증.
# 응답 (response) 이 성공이라도 reduceOnly 거절 / 부분 체결 후 정지 등으로
# 실 포지션이 의도대로 줄지 않는 케이스 발생 가능 (#77 PHB / #78 RONIN).
# 3초 = MARKET 즉시체결 + Binance internal state 반영 여유. 너무 짧으면 false-positive,
# 너무 길면 API 응답 지연 체감.
EMERGENCY_CLOSE_VERIFY_DELAY_SECONDS = 3.0

# 자동 재시도 — 1차 검증 실패 후 10초 대기 후 잔량 재청산 1회.
# 10초: rate limit 회피 + 거래소 internal state 안정화. 너무 짧으면 같은 거절 반복,
# 너무 길면 사장님 대기 시간 ↑. 재시도도 검증 → 그래도 실패면 MANUAL_CLEANUP_REQUIRED.
# 자동 재시도가 합리적인 케이스: 거래소 일시 지연, 부분 체결 후 잔량, rate-limit.
# 자동 재시도가 무의미한 케이스 (-2022 reduceOnly, -2027 마진 부족) 는 재시도 후에도
# 같은 결과 → MANUAL_CLEANUP_REQUIRED 로 빠짐. 명확한 분기는 Phase 3 후보.
EMERGENCY_CLOSE_RETRY_DELAY_SECONDS = 10.0

# 검증 성공 임계 — 90% 이상 감소면 성공 처리 (수수료/부분 체결 잔량 허용).
EMERGENCY_CLOSE_SUCCESS_THRESHOLD_RATIO = Decimal("0.9")

logger = logging.getLogger(__name__)


NO_POSITION_MARK = "exchange has no"   # _emergency_close_position_locked 의 「거래소 포지션 0」 메시지 머리


def is_no_position_error(e: Exception) -> bool:
    """🩹 Fix 478: emergency_close_position 이 「거래소에 포지션 없음(정리만 하고 STOPPED)」 으로 끝났을 때만 True.
    예전 판정 `"no" in msg and "position" in msg` 은 "position side does not match"(-4061) 같은 다른 실패도 잡아
    열린 포지션을 「이미 청산됨」으로 보던 결함(2026-10-21 Fix 477 교차 감사에서 발견)."""
    m = str(e).lower()
    return NO_POSITION_MARK in m and "position" in m


class EmergencyCloseInProgress(Exception):
    """다른 caller 가 같은 strategy 의 emergency_close 를 처리 중 — 중복 발사 방지."""
    pass


class CloseBlockedMarginAdded(Exception):
    """🛑 Fix 492b (2026-11-21 사장님): 증거금을 추가한 인스턴스는 우리 시스템이 자동 청산하지 않는다(바이낸스 강제청산까지).
    허용 = 익절(purpose="take_profit") · 사장님 직접 조작(purpose="human"). 그 밖의 자동 청산은 이 예외로 막는다."""
    pass


CLOSE_ALLOWED_WITH_MARGIN = ("take_profit", "human")   # 사장님 11/21 「익절만 허용」 + 사람이 누른 것


class PreflightCheckFailed(Exception):
    """진입 사전 검증 실패 — 거래소 호출 전에 차단 (Phase 3, 2026-05-21 사장님 요구).

    이전엔 ENTRY MARKET 의 거래소 응답이 -2027 (마진 부족) 같은 에러로 와야 알 수 있었음.
    이제 발송 전에 가용 USDT 잔액 vs 필요 마진 비교해서 사전 차단 → 거래소 호출 0,
    사용자 친절 에러 메시지로 즉시 안내.
    """
    pass

EXTEND_ORIGIN = "pump_extend"   # 📐 Fix 548: 급등 정점 1번·3번의 계획된 포지션 확장 한 번 (services/pump_flip_extend.py 만 쓴다)


class _CopySkipGate(Exception):
    """👥 3b: 복제 진입은 부모가 통과한 관문을 다시 재지 않는다(내부 신호용)."""


class ExecutionService:
    def __init__(self, db, *, api_key: str, api_secret: str, is_testnet: bool = False) -> None:
        self.db = db
        # 🔐 다계정 3a (2026-12-09): 주문 키 ≠ 전략 계정이면 get_strategy 에서 막는다(확인 불가 = 옛 동작) — services/account_guard.py
        from app.services.account_guard import AccountCheckedStrategyRepo, key_fingerprint
        self.strategy_repo = AccountCheckedStrategyRepo(StrategyRepository(db), db, key_fp=key_fingerprint(api_key), is_testnet=is_testnet)
        self.order_repo = OrderRepository(db)
        self.client = BinanceClient(api_key=api_key, api_secret=api_secret, is_testnet=is_testnet)
        self.trade_client = BinanceFuturesTradeClient(self.client)
        self.execution_router = ExecutionAdapterRouter(plain_adapter=PlainOrderAdapter(self.client), algo_adapter=None)

    def apply_leverage(self, strategy):
        return self.client.change_leverage(symbol=strategy.symbol, leverage=strategy.leverage)

    def _margin_cache_key(self, strategy) -> str:
        return f"margin_iso:account:{strategy.exchange_account_id}:symbol:{strategy.symbol}"

    def ensure_isolated_margin(self, strategy) -> None:
        """심볼의 마진 모드를 ISOLATED 로 강제 설정 (사용자 결정 2026-05-06).

        🚨 2026-06-29 v53 사장님 critical fix (#237 SLXUSDT 1539 USDT 손실!):
        옛 silent bug:
          - change_margin_type 실패 시 = warning 만 + continue!
          - 사장님 = 신 strategy = ISOLATED 의도!
          - = But = 포지션 = CROSS 그대로!
          - = 사장님 「증거금 추가」 = -4050 영구 실패!
          - = Liquidation 위험!

        신 v53:
          1. Redis 캐시 hit 시 = 실 거래소 검증 (= 캐시 신뢰성 X)!
          2. change_margin_type 실패 = critical 차단 (= silent X)!
          3. CROSS 발견 = 즉시 사장님 안내!
        """
        # Redis 캐시 hit 시 = 실 거래소 검증!
        _redis = None
        cache_hit = False
        try:
            from app.core.redis_client import get_redis_client
            _redis = get_redis_client()
            if _redis is not None and _redis.get(self._margin_cache_key(strategy)):
                cache_hit = True
        except Exception:
            _redis = None  # fail-open

        # 🚨 v53: 캐시 hit 시도 실 거래소 검증!
        if cache_hit:
            try:
                positions = self.client.get_position_info(symbol=strategy.symbol)
                # = 사장님 = 거래소 = 수동 CROSS 가능!
                # = positions = list, 각각 = {marginType: ...}
                for p in (positions if isinstance(positions, list) else [positions]):
                    margin_type = (p.get('marginType') or '').upper()
                    if margin_type == 'CROSS':
                        logger.warning(
                            "[v53] ensure_isolated_margin: 캐시 hit = But 실제 = CROSS! 강제 재변경 시도!"
                            " strategy=%s symbol=%s",
                            strategy.id, strategy.symbol,
                        )
                        # 캐시 삭제 + 강제 fallthrough!
                        try:
                            _redis.delete(self._margin_cache_key(strategy))
                        except Exception:
                            pass
                        cache_hit = False
                        break
                if cache_hit:
                    logger.debug("ensure_isolated_margin v53 cache hit + ISOLATED 검증 OK strategy=%s",
                                 strategy.id)
                    return
            except Exception as e:
                # 검증 실패 시 = 강제 fallthrough (= 안전!)
                logger.warning("[v53] 실 거래소 검증 실패 = 강제 재변경 시도! strategy=%s error=%s",
                               strategy.id, e)
                cache_hit = False

        def _mark_cached():
            if _redis is None:
                return
            try:
                _redis.setex(self._margin_cache_key(strategy), 3600, "ISOLATED")
            except Exception:
                pass

        try:
            self.client.change_margin_type(symbol=strategy.symbol, margin_type="ISOLATED")
            logger.info("ensure_isolated_margin OK strategy=%s symbol=%s", strategy.id, strategy.symbol)
            _mark_cached()
        except Exception as e:
            err_msg = str(e)
            # -4046: 이미 같은 마진 모드 (idempotent OK) — 캐시 마킹!
            if "-4046" in err_msg or "no need" in err_msg.lower():
                logger.info("ensure_isolated_margin already ISOLATED (idempotent) strategy=%s symbol=%s",
                            strategy.id, strategy.symbol)
                _mark_cached()
                return
            # 🚨 v53: -4048 (= 포지션 보유 중!) = critical!
            # = 옛 silent fail = 사장님 #237 SLXUSDT 손실!
            if "-4048" in err_msg:
                raise ValueError(
                    f"🚨 ISOLATED 변경 불가 (포지션 보유 중!) — strategy={strategy.id} symbol={strategy.symbol}!\n"
                    f"💡 사장님 즉시 조치:\n"
                    f"   1. Binance 앱 = {strategy.symbol} 옛 포지션 = 청산!\n"
                    f"   2. = 그 후 = 신 strategy 시작!\n"
                    f"   = silent bug 영구 차단 (사장님 #237 SLXUSDT 1539 USDT 손실 사건!)\n"
                    f"   error: {err_msg}"
                )
            # 🎯 Fix 120 (2026-08-26 사장님 보고): IP ban 을 「설정 오류」로 오인시키던 문구!
            #   사장님 화면에 「ISOLATED 변경 실패 = critical! Binance 앱에서 마진 모드 확인!」
            #   이 떠서 계정 설정 문제로 보였지만, 실제 원인은 Binance IP ban 이었다.
            #   → 사장님이 하실 조치는 「마진 모드 확인」이 아니라 「N초 기다리기」!
            _ban_left = 0
            try:
                from app.integrations.binance.client import get_ip_ban_remaining_sec
                _ban_left = get_ip_ban_remaining_sec()
            except Exception:
                pass
            if _ban_left > 0 or "ban active" in err_msg.lower() or "-1003" in err_msg:
                _m, _s = divmod(max(_ban_left, 0), 60)
                raise ValueError(
                    f"⏳ Binance API 일시 차단 중 (요청 과다 = IP rate limit) — "
                    f"{strategy.symbol} 진입 보류!\n"
                    f"💡 조치 = 기다리시면 자동 복구됩니다"
                    + (f" (약 {_m}분 {_s}초 남음)" if _ban_left > 0 else "")
                    + "\n"
                    f"   ⚠️ 계정/마진 모드 문제 아님 — 지금 재시도하면 차단이 더 길어집니다!\n"
                    f"   error: {err_msg}"
                )
            # 🚨 v53: 다른 에러 = critical!
            raise ValueError(
                f"🚨 ISOLATED 변경 실패 = critical! strategy={strategy.id} symbol={strategy.symbol}!\n"
                f"💡 사장님 즉시 조치 = Binance 앱 = 포지션 마진 모드 확인!\n"
                f"   error: {err_msg}"
            )

    def start_stage1(self, strategy_id: int, *, origin: str = "auto", force_market: bool = False, copy_subs: bool = False) -> Order:   # 👥 Fix 572 copy_subs: 사람이 「서브계정에도 같이 넣기」 체크   # 🗾 Fix 470 force_market: 일목 예약 신호 진입   # ⛔ Fix 371: 「전략 시작」 버튼만 origin="manual"
        self.last_copies = []                # 👥 Fix 572: 앞 호출의 결과가 남지 않게
        strategy = self.strategy_repo.get_strategy(strategy_id)
        if not strategy:
            raise ValueError("Strategy not found")
        if AccountKillSwitchService(self.db).is_enabled(strategy.exchange_account_id):
            raise ValueError("Account kill-switch is enabled; new orders are blocked")
        _halt371.check_order(self.db, strategy, action="stage1", manual_action=_halt371.is_manual_action(origin))   # ⛔ Fix 371
        # 👥 3b: 서브계정 복제 — 부모가 이미 하루 최대·변동률·지지선 관문을 통과했다. 문자열만으론 안 됨: 행이 실제 복제 자식이어야 한다.
        _is_copy_entry = str(origin or "") == "copy" and getattr(strategy, "copy_parent_id", None) is not None
        if not _halt371.is_manual_action(origin) and not _is_copy_entry:   # 🗓 가족별 하루 최대 진입 (2026-09-15) — 실제 1차 주문 직전, 자기 자신 제외
            from app.services.auto_family_registry import check_instance as _daily_check_si
            _daily_check_si(self.db, strategy, where="1차 주문")
        stage_plan = next((p for p in strategy.stage_plans if p.stage_no == 1), None)
        if not stage_plan:
            raise ValueError("Stage 1 plan not found")

        # ═══════════════════════════════════════════════════════════════
        # 📊 Fix 310 (2026-09-03 사장님): "당분간 **당일 10% 이상 상승과 하락한
        #    심볼만** 모니터링하고 포지션에 진입하도록해줘"
        #
        #   🚨 **신규 진입(1단계)에만** 건다. `trigger_next_stage` 에는 걸지 않는다 —
        #      1단계 때 12% 였다가 2단계 트리거에서 8% 로 떨어지면 사다리가 그
        #      자리에서 영원히 멈춘다. 이미 자금이 들어간 전략을 변동률로 끊으면 안 된다.
        #   ⚠️ 수동(`_quick_`)은 제외한다 — 사장님이 손으로 넣으신 것은 사장님 판단이다.
        # ═══════════════════════════════════════════════════════════════
        try:
            if _is_copy_entry:   # 👥 3b: 다시 재면 부모만 들어가고 자식만 빠지는 어긋남이 생긴다
                raise _CopySkipGate()
            from app.services.chg24_entry_gate import passes as _chg24_passes
            _tpl_name = None
            try:
                from app.models.strategy_template import StrategyTemplate as _STpl
                _t = (self.db.get(_STpl, strategy.strategy_template_id)
                      if strategy.strategy_template_id else None)
                _tpl_name = _t.name if _t else None
            except Exception:
                _tpl_name = None
            _ok24, _why24 = _chg24_passes(
                self.db, self.client, strategy.symbol, template_name=_tpl_name,
            )
        except _CopySkipGate:
            _ok24, _why24 = True, "복제(부모 통과)"
        except Exception as _ge:      # 게이트 자체가 깨져도 매매를 막지 않는다
            logger.warning("[Fix310] 게이트 오류 → 통과: %s", _ge)
            _ok24, _why24 = True, "게이트 오류 (fail-open)"
        if not _ok24:
            logger.info(
                "[Fix310] %s #%s 1단계 진입 차단 — %s",
                strategy.symbol, strategy.id, _why24,
            )
            raise ValueError(f"[Fix310] {strategy.symbol} 진입 차단: {_why24}")

        # ═══════════════════════════════════════════════════════════════
        # 📐 Fix 327 (2026-09-03 사장님) — 지지선 7점 판정
        #
        #   사장님: "차트와 보조지표 급등과 급락 그리고 보합 그리고 다시
        #            **지지반등과 지지선 추가 하락**시 보조지표의 움직임과
        #            수치를 전문가가 분석해서 **수치화**"
        #
        #   차트분석 에이전트팀 실측 (30심볼 x 15m/1h/4h x 300봉, 접촉 264건):
        #     score >= 6  LONG   승률 70.6% (A 75.0 / B 64.3)   기준선 55.0%
        #     score <= 1  SHORT  승률 63.9% (A 72.2 / B 60.5)
        #     2~5 구간은 관망 = 진입 금지
        #
        #   🚨 **반등을 보고 들어가면 진다.** 아래꼬리·RSI 상향전환·거래량 급증은
        #      전부 부호가 반대이거나 "이미 반등해서 비싸게 사는" 아티팩트였다.
        #      15m MACD hist 「상승 중」은 **역방향 지표**로 채택했다(d=-0.380).
        #      → 사장님 사상("조정 구간에 미리미리 분할, 바닥 확인 X")과 같다.
        #
        #   ⚠️ 지지선 **접촉 시점**이 아니면 막지 않는다 — 판정식이 접촉 264건으로
        #      만들어졌으므로 다른 자리에 적용하면 표본 밖이다.
        #   ⚠️ 기본 OFF (`support_score_gate_enabled`). fail-open.
        #   🚨 여기(1단계)에만 건다. `trigger_next_stage` 에 걸면 사다리가 멈춘다.
        # ═══════════════════════════════════════════════════════════════
        try:
            if _is_copy_entry:
                raise _CopySkipGate()
            from app.services.support_score import evaluate as _sup_eval
            _oks, _whys, _ds = _sup_eval(
                self.db, self.client, strategy.symbol, strategy.side,
            )
        except _CopySkipGate:
            _oks, _whys = True, ""
        except Exception as _se:      # 게이트가 깨져도 매매를 막지 않는다
            logger.warning("[Fix327] 게이트 오류 → 통과: %s", _se)
            _oks, _whys = True, "게이트 오류 (fail-open)"
        if not _oks:
            logger.info(
                "[Fix327] %s #%s %s 1단계 진입 차단 — %s",
                strategy.symbol, strategy.id, strategy.side, _whys,
            )
            raise ValueError(f"[Fix327] {strategy.symbol} 진입 차단: {_whys}")
        if _whys:
            logger.info("[Fix327] %s #%s %s — %s",
                        strategy.symbol, strategy.id, strategy.side, _whys)

        self.ensure_isolated_margin(strategy)  # 2026-05-06 (사용자 결정): 모든 거래 ISOLATED
        self.apply_leverage(strategy)
        order = self._place_stage_entry_order(strategy, stage_plan, force_market=force_market)
        strategy.status = "STAGE1_OPEN_PENDING"
        strategy.current_stage = 1
        self.db.commit()
        self.db.refresh(order)
        # 2026-05-11 (사용자 요청): 단계 1 진입 시 추가 증거금 자동 투입 (옵션).
        # additional_margin_usdt > 0 이면 add_position_margin 호출. 실패해도 entry 자체는
        # 정상 진행 — 사용자에게 RiskEvent + Telegram 알림. 호출자(API) 가 그 처리.
        add_m = stage_plan.additional_margin_usdt
        if add_m and Decimal(str(add_m)) > 0:
            try:
                self.add_position_margin(strategy_id, amount=Decimal(str(add_m)))
                logger.info(
                    "start_stage1: additional margin +%s USDT applied to strategy=%s symbol=%s",
                    add_m, strategy_id, strategy.symbol,
                )
            except Exception as e:
                logger.warning(
                    "start_stage1: additional margin failed strategy=%s: %s (entry already placed)",
                    strategy_id, e,
                )
                # entry 는 정상이라 raise 안 함 — 별도 RiskEvent 만 기록
                self.db.add(RiskEvent(
                    strategy_instance_id=strategy_id,
                    event_type="STAGE_ADDITIONAL_MARGIN_FAILED",
                    severity="WARN",
                    title="⚠️ 단계 1 추가 증거금 투입 실패 (entry 는 정상)",
                    message=f"단계 1 entry 정상 발사. 추가 증거금 {add_m} USDT 투입 실패: {e}. 수동 처리 필요.",
                    event_payload={"strategy_id": strategy_id, "stage_no": 1, "amount": str(add_m), "error": str(e)},
                ))
                self.db.commit()
        # 👥 다계정 3b: 주 계정 자동 1차 주문이 나간 뒤 서브계정 복제(스위치 copy_orders_mode=on 일 때만 · 실패는 부모에 영향 없음)
        try:
            from app.services.copy_orders import spawn_copies
            # Fix 540: 부모가 실제로 낸 주문 종류를 따른다 — force_market 뿐 아니라 trigger_price 없이 시장가로 나간 경우도 포함
            self.last_copies = spawn_copies(self.db, strategy, origin=origin, force_market=(order.order_type == "MARKET"), manual_opt_in=copy_subs is True)
        except Exception as _cpe:  # noqa: BLE001
            logger.warning("[3b] 복제 호출 실패 strategy=%s: %s", strategy_id, type(_cpe).__name__)
        return order

    def trigger_next_stage(
        self, strategy_id: int, stage_no: int, *, force_market: bool = False, origin: str = "auto",
    ) -> Order:
        """단계 진입 발주.

        Args:
            force_market: True 면 trigger_price 가 있어도 **MARKET** 으로 나간다.

        🚨 Fix 260 (2026-09-01): 「정점-주춤」 진입은 반드시 force_market=True 다.
           그 판정은 「극값에서 되돌아온 순간」에 발동하므로 mark 가 trigger 의
           **반대편**에 있다. 그대로 LIMIT 을 걸면 체결되지 않는데,
             - current_stage 는 발주만으로 올라가고 (아래 :250 부근)
             - reconcile_worker 가 2분 뒤 「포지션 != 0」만 보고 is_triggered=True 로
               거짓 회복시킨다
           => **자본은 안 들어갔는데 단계는 소진되고 좀비 LIMIT 이 호가창에 남는다.**
           stage_plan.trigger_price 는 지우지 않는다 (사다리 기록·재앵커 보존).
        """
        strategy = self.strategy_repo.get_strategy(strategy_id)
        if not strategy:
            raise ValueError("Strategy not found")
        # 2026-05-04 fix: kill-switch 가 stage 1 (start_stage1) 에만 체크되던 버그.
        # stage 2~10 자동 진입은 신규 거래임에도 차단 안 돼 kill-switch 안전장치 부분 무력.
        # 이제는 모든 stage 진입에서 차단.
        if AccountKillSwitchService(self.db).is_enabled(strategy.exchange_account_id):
            raise ValueError(
                f"Account kill-switch is enabled; stage {stage_no} entry blocked. "
                "Kill-switch 를 해제한 후 재시도하세요."
            )
        _halt371.check_order(self.db, strategy, action=f"stage{stage_no}",
                             manual_action=_halt371.is_manual_action(origin))   # ⛔ Fix 371 (단계 정리 Fix 304 보다 먼저)
        stage_plan = next((p for p in strategy.stage_plans if p.stage_no == stage_no), None)
        if not stage_plan:
            raise ValueError(f"Stage {stage_no} plan not found")

        # ═══════════════════════════════════════════════════════════════════
        # ✂️ Fix 304 (2026-09-03 사장님): 다음 단계 진입 **전에** 기존 포지션을
        #    「10 USDT 만 남기고」 청산한다.
        #
        #    사장님: "모든 단계에서 청산은 10usdt 만 남기고 모두 청산하고
        #             다음 단계 진입하게 해줘 ... 전략 인스턴스에 남겨둬야 겠어"
        #
        #    이걸 켜면 단계 전환이 **물타기 → 손절 후 재진입** 으로 바뀐다.
        #    지금은 기존 포지션을 그대로 두고 얹어서 평단이 계속 오염된다
        #    (실측 #2032: 0.01550 → 0.02531, 5단계 손실률 -88.17%).
        #
        #    기본 OFF. 사장님이 `stage_trim_before_next_enabled=1` 로 켠다.
        #
        #    🚨 청산 실패가 다음 단계 진입을 막지 않게 한다면 **물타기가 그대로
        #       일어난다**. 그래서 여기서는 fail-CLOSED 로 둔다 — 남길 수량을
        #       확정하지 못하면 단계 진입 자체를 하지 않는다. 실제 자금이므로
        #       "반쯤 실행된 상태"가 가장 위험하다.
        # ═══════════════════════════════════════════════════════════════════
        self._trim_before_stage(strategy, stage_no)   # ✂️ Fix 304

        order = self._place_stage_entry_order(strategy, stage_plan, force_market=force_market)
        strategy.current_stage = stage_no
        # 2026-05-04 fix: 옵션 C 1~10단계 동적 — 이전엔 2/3/4 만 dict 있어 5+ stage 진입 시
        # status 변경 안 됨. f-string 으로 N단계 모두 STAGE{N}_OPEN_PENDING 처리.
        if 2 <= stage_no <= 10:
            strategy.status = f"STAGE{stage_no}_OPEN_PENDING"
        self.db.commit()
        self.db.refresh(order)
        return order

    def _margin_added_blocks(self, strategy_id: int, purpose: str) -> bool:
        """Fix 492b: 증거금 추가 기록(RiskEvent ADD_MARGIN_SUCCESS amount>0)이 있고 purpose 가 허용 목록 밖이면 True.
        기록 읽기 실패는 False(옛 동작) — Fix 492 와 같은 방향."""
        if purpose in CLOSE_ALLOWED_WITH_MARGIN:
            return False
        try:
            from app.services.risk_service import RiskService
            added = RiskService(self.db)._added_margin_recorded(strategy_id)
        except Exception as e:  # noqa: BLE001
            logger.warning("[Fix492b] #%s 증거금 추가 기록 읽기 실패 → 옛 동작: %s", strategy_id, e)
            return False
        if added > 0:
            logger.warning("[Fix492b] #%s 자동 청산(%s) 차단 — 증거금 추가 %s USDT 인스턴스 = 우리 시스템 청산 없음(익절·사람 조작만)",
                           strategy_id, purpose, added)
            return True
        return False

    def emergency_close_position(
        self, strategy_id: int, *, quantity: Decimal,
        for_stage_transition: bool = False,
        purpose: str = "auto",
    ) -> Order:
        # 🛑 Fix 492b (2026-11-21 사장님 「증거금을 추가해서 모두 바이낸스 강제청산전까지 우리 시스템에서는 모든 인스턴스에서
        #   청산은 없어」 · 범위 = 「익절만 허용」): 모든 청산이 지나는 이 한 곳에서 막는다(경로별로 흩어 막지 않음 — 헌법 6).
        #   purpose: "take_profit"(익절) · "human"(사장님이 화면에서 누름) 만 증거금 추가 인스턴스를 닫을 수 있다.
        if self._margin_added_blocks(strategy_id, purpose):
            raise CloseBlockedMarginAdded(
                f"strategy_id={strategy_id} 증거금 추가 인스턴스 — 자동 청산({purpose}) 차단, 익절·사람 조작만 허용"
            )
        # 2026-05-08 (사용자 #120 DYDXUSDT orphan 사례): emergency_close_position 이
        # 같은 strategy 에 대해 동시 다발 호출되면 (manual stop API + tp_sl_orchestrator
        # + admin cleanup 등) 같은 양 (예: 245 DYDX) 이 여러 번 청산되어 거래소-DB
        # 불일치 → orphan → KS 발동. caller 측 락이 다 따로라 함수 자체에 idempotency
        # 락 추가. TTL 5s — 중복 차단엔 충분, 정상 retry 는 통과 가능.
        redis_client = get_redis_client()
        lock_key = f"lock:strategy:{strategy_id}:emergency_close"
        try:
            with redis_lock(redis_client, lock_key, ttl_seconds=5, wait_timeout_seconds=0):
                return self._emergency_close_position_locked(
                    strategy_id, quantity=quantity,
                    for_stage_transition=for_stage_transition,
                )
        except RedisLockError:
            logger.warning(
                "emergency_close_position skipped — duplicate call within 5s window: strategy_id=%s qty=%s",
                strategy_id, quantity,
            )
            raise EmergencyCloseInProgress(
                f"strategy_id={strategy_id} 의 청산이 이미 진행 중 — 중복 호출 차단"
            )

    def _emergency_close_position_locked(
        self, strategy_id: int, *, quantity: Decimal,
        for_stage_transition: bool = False,
    ) -> Order:
        strategy = self.strategy_repo.get_strategy(strategy_id)
        if not strategy:
            raise ValueError("Strategy not found")
        # Bug #8 fix (2026-04-29): 포지션이 0 인 전략에 대한 reduceOnly 주문은
        # Binance 가 -2022 "ReduceOnly Order is rejected" 로 거절.
        # Bug #8 강화 (2026-04-29 PM): DB 의 quantity 가 stale 일 수 있어 (예: REENTRY_READY
        # 상태인데 current_position_qty 가 옛값) 진짜 거래소 포지션을 먼저 확인.
        # 거래소가 0 이면 미체결 주문만 취소하고 STOPPED 마킹.
        try:
            position_risk = self.client.get_position_risk(symbol=strategy.symbol)
            if isinstance(position_risk, dict):
                position_risk = [position_risk]
            actual_position = Decimal("0")
            for item in position_risk:
                if item.get("symbol") == strategy.symbol and item.get("positionSide") == strategy.side:
                    actual_position = abs(Decimal(str(item.get("positionAmt", "0"))))
                    break
        except Exception:
            actual_position = abs(Decimal(str(quantity))) if quantity else Decimal("0")
        if actual_position == 0:
            # 거래소에 포지션 없음 — 미체결 주문 취소만 + STOPPED
            try:
                self.client.cancel_all_orders(symbol=strategy.symbol)
            except Exception:
                pass
            strategy.status = "STOPPED"
            strategy.current_position_qty = Decimal("0")
            self.db.commit()
            raise ValueError(
                f"Exchange has no {strategy.side} position for {strategy.symbol}; "
                "cancelled pending orders and marked STOPPED. No reduceOnly market order sent."
            )
        # 거래소 실 포지션과 비교하여 cap 만 함 (요청 qty 가 더 크면 거래소 값으로 줄임).
        # 이전 버전은 무조건 quantity = actual_position 으로 덮어쓰는 critical bug:
        # 부분 TP1 요청 (25% = 199) 도 거래소 풀 포지션 (798) 으로 닫혀버림.
        # 부분 TP/SL 정상 동작을 위해 over-close 만 방지하는 cap 으로 변경.
        try:
            req_qty = abs(Decimal(str(quantity))) if quantity else Decimal("0")
        except Exception:
            req_qty = Decimal("0")
        if req_qty <= 0 or req_qty > actual_position:
            quantity = actual_position  # 요청 없거나 실 포지션 초과 시 풀 청산
        else:
            quantity = req_qty  # 부분 청산 정상 진행 (TP1 25% 등)
        # 🚨 2026-06-08 사장님 critical fix (BEATUSDT silent bug):
        # 사장님 수동 익절 25% 실행 → STAGE4_OPEN → STOPPING 강제 = 「종료 중」 표시
        # = 사장님 의도 X! (사장님 = 25% 만 청산 + strategy 유지 의도)
        # 진짜 fix: is_full_close 검증 = 부분 청산 시 = 옛 status 유지.
        is_full_close = (req_qty <= 0 or req_qty >= actual_position)
        # 🚨 2026-07-24 v127 CRITICAL fix: 전량 청산 시 = 미체결 LIMIT 자동 취소!
        #   옛 silent bug: MARKET close만 발송 + 미체결 LIMIT 방치 =
        #   긴급 종료 후 = LIMIT 도달 시 = 좀비 신 포지션 생성!
        #   부분 청산 (TP) = 정상 유지 필요 = 취소 X.
        # 🚨 Fix 305: **단계 전환 중**의 전량 폴백에서는 취소하지 않는다.
        #   여기서 cancel_all_orders 를 하면 아직 안 걸린 2·3단계 LIMIT 이
        #   지워져 사다리가 통째로 사라진다. 곧바로 다음 단계를 발주하므로
        #   좀비 위험(v127 이 막으려던 것)도 없다.
        if is_full_close and not for_stage_transition:
            try:
                self.client.cancel_all_orders(symbol=strategy.symbol)
                logger.info(
                    "[emergency_close v127] cancel_all_orders 완료 (좀비 방지): strategy=%s symbol=%s",
                    strategy.id, strategy.symbol,
                )
            except Exception as _ce:
                logger.warning(
                    "[emergency_close v127] cancel_all_orders 실패 (계속!): strategy=%s error=%s",
                    strategy.id, _ce,
                )
        side = "SELL" if strategy.side == "LONG" else "BUY"
        position_side = strategy.side
        client_order_id = self._new_client_order_id(strategy.symbol, "EXIT")
        # Bug fix (2026-05-02 evening, #79 race condition 사례):
        # 이전 흐름:
        #   1) place_market_order → 즉시 체결 + Binance stream EXIT FILLED 이벤트 발송
        #   2) Order DB 추가
        #   3) strategy.status = STOPPING
        #   4) commit
        # user-stream worker 가 1)의 stream event 를 받았을 때 우리 transaction 이
        # 4)의 commit 전이라 다른 session 에서는 옛 status (예: TP3_DONE_PARTIAL) 를 봄
        # → stream_service 의 STOPPING 분기 못 타고 else (REENTRY_READY) 로 잘못 빠짐.
        # 새 흐름: status 변경을 먼저 commit 해서 외부 worker 에게 노출한 뒤 거래소 호출.
        # 단, _execute_take_profit 에서 호출되는 경우 status 가 이미 TP/COMPLETED 로 갔으므로
        # 무조건 STOPPING 으로 덮어쓰지 않게 — current status 가 STAGE_X_OPEN 류일 때만.
        # 2026-05-06: TP1~10_DONE_PARTIAL 모두 보호 (10단계 익절 확장).
        # 🌟 2026-06-08: is_full_close 검증 추가 (부분 청산 = 옛 status 유지 = 사장님 의도)
        from app.core.strategy_status import TOTAL_TP_LEVELS as _TPMAX   # Fix 186
        _TP_PARTIAL_SET = {f"TP{n}_DONE_PARTIAL" for n in range(1, _TPMAX + 1)}
        if strategy.status not in ({"COMPLETED", "REENTRY_READY", "STOPPED"} | _TP_PARTIAL_SET):
            if is_full_close and not for_stage_transition:
                strategy.status = "STOPPING"  # 풀 청산 = STOPPING 정상
            elif is_full_close:
                # 🚨 Fix 305: 단계 전환 중이면 STOPPING 을 찍지 않는다.
                #   reconcile 의 `_detect_stopping_stuck` 은 포지션 수량을 보지 않고
                #   status/updated_at 만으로 5분 뒤 MANUAL_CLEANUP_REQUIRED 를 찍는다.
                #   또 이 사이 EXIT 체결이 도착하면 stream_service 가 STOPPING →
                #   STOPPED(터미널)로 확정해 전략이 죽는다. 호출자가 곧바로
                #   STAGE{n}_OPEN_PENDING 으로 덮으므로 여기서는 손대지 않는다.
                logger.info(
                    "[Fix305] %s #%s 단계 전환 중 전량 정리 — STOPPING 마킹 생략",
                    strategy.symbol, strategy.id,
                )
            # 부분 청산 = 옛 status (예: STAGE4_OPEN) 유지 = 사장님 자율 운영 보장
        self.db.commit()
        # A03 fix (audit 2026-05-02): 거래소 호출 실패 시 명시적 로깅 + RiskEvent 기록.
        # 2026-05-13 v4 fix (사용자 #26 JELLYJELLYUSDT 4차 fix):
        # v3 (28자 + underscore) 적용 후에도 -4015 지속 → cid 가 진짜 원인 아닐 수 있음.
        # Fallback: -4015 발생 시 newClientOrderId 빼고 재시도 (Binance 자동 생성).
        # 만약 자동 cid 로도 실패 → real cause 가 cid 무관 (symbol/qty/account 등) — 그 에러가 진짜 원인.
        def _do_place(use_cid: str | None) -> dict:
            if use_cid:
                return self.trade_client.place_market_order(
                    symbol=strategy.symbol, side=side, position_side=position_side,
                    quantity=quantity, new_client_order_id=use_cid,
                )
            # cid 없이 raw payload 로 호출 → Binance 자동 생성
            payload = {
                "symbol": strategy.symbol, "side": side, "positionSide": position_side,
                "type": "MARKET", "quantity": str(quantity),
            }
            return self.client.place_order(payload)

        try:
            response = _do_place(client_order_id)
        except Exception as e:
            err_str = str(e)
            # -4015 fallback: cid 빼고 재시도 (Binance 가 자동 생성)
            if "-4015" in err_str or "Client order id" in err_str:
                logger.warning(
                    "emergency_close: -4015 with cid=%s, retrying WITHOUT newClientOrderId (Binance auto-generate). "
                    "primary_err=%s", client_order_id, err_str,
                )
                try:
                    response = _do_place(None)  # 자동 생성 시도
                    binance_cid = response.get("clientOrderId", "")
                    logger.info(
                        "emergency_close: succeeded without our cid — Binance auto cid=%s strategy_id=%s",
                        binance_cid, strategy.id,
                    )
                    client_order_id = binance_cid or client_order_id  # DB 저장용 (auto cid 우선)
                except Exception as retry_err:
                    # 자동 cid 도 실패 → 진짜 원인은 cid 무관 (symbol/qty/account/position 등)
                    logger.error(
                        "emergency_close: failed EVEN without cid — real underlying issue: %s", retry_err,
                    )
                    self.db.add(RiskEvent(
                        strategy_instance_id=strategy.id,
                        event_type="EMERGENCY_CLOSE_PLACE_FAILED",
                        severity="ERROR",
                        title="Emergency close 시장가 주문 발송 실패 (auto-cid 도 실패)",
                        message=f"symbol={strategy.symbol} qty={quantity} side={side} primary_err={err_str} retry_err={retry_err}",
                        event_payload={"strategy_id": strategy.id, "quantity": str(quantity), "side": side, "primary_error": err_str, "retry_error": str(retry_err)},
                    ))
                    self.db.commit()
                    capture_strategy_event(
                        "emergency_close failed even without cid",
                        level="error",
                        strategy_id=strategy.id, symbol=strategy.symbol, side=strategy.side,
                        account_id=strategy.exchange_account_id, error=retry_err,
                        extras={"quantity": str(quantity), "primary_error": err_str},
                        tags={"event_type": "EMERGENCY_CLOSE_PLACE_FAILED_EVEN_AUTO_CID"},
                    )
                    raise retry_err
            elif "-4131" in err_str or "PERCENT_PRICE" in err_str:
                # 2026-05-19 (#62 MLNUSDT): 저유동성 심볼 MARKET 청산이 PERCENT_PRICE
                # 밴드 밖 → -4131. 밴드 경계가 LIMIT GTC 로 폴백 (가능한 만큼 즉시
                # 청산 + 잔여 유효주문 대기 → reconcile 추적). 전량 실패 루프 차단.
                logger.warning(
                    "emergency_close: -4131 PERCENT_PRICE — LIMIT 폴백 시도 strategy=%s symbol=%s",
                    strategy.id, strategy.symbol,
                )
                try:
                    response = self._emergency_close_limit_fallback(
                        strategy, side=side, position_side=position_side,
                        quantity=quantity, client_order_id=client_order_id,
                    )
                    _emergency_order_type = "LIMIT"
                    _emergency_tif = "GTC"
                    self.db.add(RiskEvent(
                        strategy_instance_id=strategy.id,
                        event_type="EMERGENCY_CLOSE_LIMIT_FALLBACK",
                        severity="WARN",
                        title="⚠️ 저유동성 청산 — MARKET 거부(-4131) → LIMIT 폴백",
                        message=(
                            f"{strategy.symbol} {side} qty={quantity} — 호가 얇아 MARKET "
                            f"-4131. PERCENT_PRICE 밴드 경계 LIMIT GTC 발송 (잔여는 대기)."
                        ),
                        event_payload={"strategy_id": strategy.id, "quantity": str(quantity), "side": side},
                    ))
                    self.db.commit()
                except Exception as fb_err:
                    logger.error(
                        "emergency_close: -4131 LIMIT 폴백도 실패 strategy=%s err=%s",
                        strategy.id, fb_err,
                    )
                    self.db.add(RiskEvent(
                        strategy_instance_id=strategy.id,
                        event_type="EMERGENCY_CLOSE_PLACE_FAILED",
                        severity="ERROR",
                        title="Emergency close 실패 (-4131 + LIMIT 폴백 실패)",
                        message=f"symbol={strategy.symbol} qty={quantity} side={side} market_err={err_str} fallback_err={fb_err}",
                        event_payload={"strategy_id": strategy.id, "quantity": str(quantity), "side": side, "market_error": err_str, "fallback_error": str(fb_err)},
                    ))
                    self.db.commit()
                    capture_strategy_event(
                        "emergency_close -4131 limit fallback failed",
                        level="error", strategy_id=strategy.id, symbol=strategy.symbol,
                        side=strategy.side, account_id=strategy.exchange_account_id, error=fb_err,
                        extras={"quantity": str(quantity), "market_error": err_str},
                        tags={"event_type": "EMERGENCY_CLOSE_4131_FALLBACK_FAILED"},
                    )
                    raise fb_err
            else:
                # -4015 외 다른 에러 — 기존 처리
                logger.error(
                    "emergency_close place_market_order failed: strategy_id=%s symbol=%s qty=%s side=%s error=%s",
                    strategy.id, strategy.symbol, quantity, side, e,
                )
                self.db.add(RiskEvent(
                    strategy_instance_id=strategy.id,
                    event_type="EMERGENCY_CLOSE_PLACE_FAILED",
                    severity="ERROR",
                    title="Emergency close 시장가 주문 발송 실패",
                    message=f"symbol={strategy.symbol} qty={quantity} side={side} error={e}",
                    event_payload={"strategy_id": strategy.id, "quantity": str(quantity), "side": side, "error": str(e)},
                ))
                self.db.commit()
                capture_strategy_event(
                    "emergency_close place_market_order failed",
                    level="error",
                    strategy_id=strategy.id, symbol=strategy.symbol, side=strategy.side,
                    account_id=strategy.exchange_account_id, error=e,
                    extras={"quantity": str(quantity), "exit_side": side},
                    tags={"event_type": "EMERGENCY_CLOSE_PLACE_FAILED"},
                )
                raise
        _ot = locals().get("_emergency_order_type", "MARKET")
        _tif = locals().get("_emergency_tif", None)
        order = Order(strategy_instance_id=strategy.id, stage_no=None, purpose="EXIT", symbol=strategy.symbol, side=side, position_side=position_side, order_type=_ot, time_in_force=_tif, client_order_id=client_order_id, exchange_order_id=response.get("orderId"), trigger_price=None, price=Decimal(str(response.get("price"))) if response.get("price") and Decimal(str(response.get("price"))) > 0 else (Decimal(str(response.get("avgPrice"))) if response.get("avgPrice") else None), orig_qty=quantity, executed_qty=Decimal(str(response.get("executedQty", "0"))), avg_price=Decimal(str(response.get("avgPrice"))) if response.get("avgPrice") else None, status=response.get("status", "NEW"), raw_request={"symbol": strategy.symbol, "side": side, "positionSide": position_side, "type": _ot, "quantity": str(quantity), "newClientOrderId": client_order_id}, raw_response=response)
        self.order_repo.create(order)
        self.db.commit()

        # 2026-05-21 Phase 2 post-verify (#77/#78 사후 사장님 요구):
        # 청산 주문 「접수」 응답은 받았지만 거래소가 실제로 포지션을 줄였는지 별개.
        # reduceOnly 거절 / 부분 체결 후 멈춤 / 거래소 내부 지연 등의 케이스 발생 가능.
        #
        # Phase 2B (사장님 요구 — 진입/TP/SL 도 검증):
        #   - MARKET 청산 모두 검증 (이전엔 STOPPING 만 — TP/SL 누락됐었음)
        #   - is_full_close=True (전량): 검증 실패 시 MANUAL_CLEANUP_REQUIRED 전환 (기존 흐름)
        #   - is_full_close=False (부분 — TP): 검증 실패 시 알림만 (status 변경 X)
        #     이유: `_execute_take_profit` 가 호출 후 status 를 TP_N_DONE_PARTIAL 로 덮어쓰므로
        #          여기서 status MANUAL_CLEANUP_REQUIRED 로 set 해도 무효화됨 (race).
        # LIMIT 폴백은 즉시 체결 보장 X → 검증 skip (reconcile/Phase 1 가드가 백업).
        if _ot == "MARKET":
            is_full_close = quantity >= actual_position
            self._verify_emergency_close_applied(
                strategy,
                initial_position=actual_position,
                requested_close_qty=quantity,
                is_full_close=is_full_close,
            )

        return order

    def _fetch_current_position_qty(self, strategy) -> Decimal | None:
        """거래소에서 현재 포지션 qty (절댓값) 조회. 실패 시 None.

        emergency_close 검증 + 재시도 검증에서 공통 사용.
        """
        try:
            position_risk = self.client.get_position_risk(symbol=strategy.symbol)
            if isinstance(position_risk, dict):
                position_risk = [position_risk]
            for item in position_risk:
                if (
                    item.get("symbol") == strategy.symbol
                    and item.get("positionSide") == strategy.side
                ):
                    return abs(Decimal(str(item.get("positionAmt", "0"))))
            return Decimal("0")  # matched=None = 포지션 없음
        except Exception as e:
            logger.warning(
                "post-verify get_position_risk 실패: strategy=%s err=%s", strategy.id, e,
            )
            return None

    def _is_close_successful(
        self, *, initial_position: Decimal, post_position: Decimal,
        requested_close_qty: Decimal,
    ) -> bool:
        """청산 성공 판정 — 의도된 감소량의 90% 이상이면 성공.

        수수료 / 부분 체결 잔량 허용. 분자: 실 감소량, 분모: 요청 청산 qty.
        """
        actual_reduction = initial_position - post_position
        success_threshold = requested_close_qty * EMERGENCY_CLOSE_SUCCESS_THRESHOLD_RATIO
        return actual_reduction >= success_threshold

    def _verify_emergency_close_applied(
        self,
        strategy,
        *,
        initial_position: Decimal,
        requested_close_qty: Decimal,
        is_full_close: bool = True,
    ) -> None:
        """청산 주문 후 거래소 포지션 검증 + 자동 재시도 1회 + 실패 시 알림/전환.

        흐름:
          1) 3초 대기 → 거래소 포지션 조회
          2) 90% 이상 감소 → 성공, status 유지
          3) 1차 검증 실패 → 10초 대기 → 잔량 재청산 발송 (자동 재시도 1회)
          4) 재시도 검증 → 성공 시 정상, 실패 시:
             - is_full_close=True (긴급/SL 전량 청산): MANUAL_CLEANUP_REQUIRED 전환 + 텔레그램
             - is_full_close=False (TP 부분 청산): 알림만 (status 변경 X, race 방지)

        의도:
          - 사장님 부담 최소화 — 거래소 일시 지연/부분 체결/rate-limit 케이스 자동 회복
          - 자동 재시도 무의미한 케이스 (-2022 reduceOnly, -2027 마진부족) 는 재시도 후에도
            같은 결과 → MANUAL_CLEANUP_REQUIRED (전량) 또는 알림 (부분) 로 빠짐
          - 자동 STOPPED 차단 — 사장님이 거래소에서 직접 청산 후 「✅ 처리 완료」 명시적 ack
          - TP 부분 청산 실패 시 status 변경 안 함 — `_execute_take_profit` 의 status 덮어
            쓰기 race 방지. 다음 cycle 에서 자연 재평가 + 알림으로 사장님 인지.

        검증 호출 자체 실패 (네트워크) 시 status 변경 안 함 — Phase 1 의 5분 가드 백업.
        """
        # ===== 1차 검증 =====
        time.sleep(EMERGENCY_CLOSE_VERIFY_DELAY_SECONDS)
        post_position = self._fetch_current_position_qty(strategy)
        if post_position is None:
            # 검증 호출 자체 실패 — Phase 1 5분 가드가 백업. 보수적으로 status 유지.
            return
        if self._is_close_successful(
            initial_position=initial_position, post_position=post_position,
            requested_close_qty=requested_close_qty,
        ):
            logger.info(
                "emergency_close 1차 검증 성공: strategy=%s initial=%s post=%s",
                strategy.id, initial_position, post_position,
            )
            return

        # ===== 자동 재시도 1회 =====
        # 🚨 Fix 305 (2026-09-03): 재시도가 **요청분을 넘지 않게** 캡한다.
        #
        #   옛 코드 `retry_qty = post_position` 은 「거래소에 남은 전부」를 던졌다.
        #   부분 청산에서는 이것이 치명적이다 — Fix 304 가 「10 USDT 만 남기고」
        #   95% 를 닫았는데 1차 검증이 미달로 보면, 재시도가 **남기려던 10 USDT
        #   까지 전부** 시장가로 던진다. 포지션이 0 이 되면 stream_service 가
        #   전량 청산으로 보고 REENTRY_READY 로 종료시킨다.
        #   = 사양이 조용히 「100% 청산 후 종료」로 바뀐다.
        #
        #   올바른 재시도량 = 「요청했는데 아직 안 닫힌 만큼」이다.
        _reduced = (initial_position or Decimal("0")) - post_position
        _shortfall = (requested_close_qty or Decimal("0")) - _reduced
        retry_qty = min(post_position, _shortfall if _shortfall > 0 else Decimal("0"))
        if retry_qty <= 0:
            # 사실 닫혔는데 race 로 0 반환된 케이스 — 성공으로 간주.
            return

        logger.warning(
            "emergency_close 1차 검증 실패 → 자동 재시도 (%.0f초 후): "
            "strategy=%s initial=%s post=%s retry_qty=%s",
            EMERGENCY_CLOSE_RETRY_DELAY_SECONDS, strategy.id, initial_position,
            post_position, retry_qty,
        )
        self.db.add(RiskEvent(
            strategy_instance_id=strategy.id,
            event_type="EMERGENCY_CLOSE_RETRY_ATTEMPTED",
            severity="WARN",
            title=f"🔁 청산 자동 재시도 — #{strategy.id} {strategy.symbol} {strategy.side}",
            message=(
                f"1차 검증 실패 — 잔량 {retry_qty} 재청산 시도. "
                f"성공 시 정상 종료, 실패 시 MANUAL_CLEANUP_REQUIRED 전환."
            ),
            event_payload={
                "strategy_id": strategy.id,
                "initial_position": str(initial_position),
                "post_position_after_first": str(post_position),
                "retry_qty": str(retry_qty),
            },
        ))
        self.db.commit()

        time.sleep(EMERGENCY_CLOSE_RETRY_DELAY_SECONDS)

        side = "SELL" if strategy.side == "LONG" else "BUY"
        retry_cid = self._new_client_order_id(strategy.symbol, "EXIT_RETRY")
        try:
            self.trade_client.place_market_order(
                symbol=strategy.symbol, side=side, position_side=strategy.side,
                quantity=retry_qty, new_client_order_id=retry_cid,
            )
        except Exception as e:
            # 재시도 호출 자체 실패 → 분기별 처리 (전량: MANUAL_CLEANUP_REQUIRED / 부분: 알림만)
            logger.warning(
                "emergency_close 재시도 발송 실패: strategy=%s err=%s — fail-handler 분기",
                strategy.id, e,
            )
            self._handle_close_verify_failure(
                strategy,
                initial_position=initial_position,
                post_position=post_position,
                requested_close_qty=requested_close_qty,
                retry_error=str(e),
                is_full_close=is_full_close,
            )
            return

        # 재시도 검증
        time.sleep(EMERGENCY_CLOSE_VERIFY_DELAY_SECONDS)
        post_retry = self._fetch_current_position_qty(strategy)
        if post_retry is None:
            # 재시도 후 검증 호출 실패 — 보수적으로 fail-handler 분기
            self._handle_close_verify_failure(
                strategy,
                initial_position=initial_position,
                post_position=post_position,
                requested_close_qty=requested_close_qty,
                retry_error="post-retry verify call failed",
                is_full_close=is_full_close,
            )
            return

        if self._is_close_successful(
            initial_position=initial_position, post_position=post_retry,
            requested_close_qty=requested_close_qty,
        ):
            logger.info(
                "emergency_close 재시도 성공: strategy=%s post_retry=%s",
                strategy.id, post_retry,
            )
            self.db.add(RiskEvent(
                strategy_instance_id=strategy.id,
                event_type="EMERGENCY_CLOSE_RETRY_SUCCEEDED",
                severity="INFO",
                title=f"✅ 청산 재시도 성공 — #{strategy.id} {strategy.symbol} {strategy.side}",
                message=(
                    f"1차 검증 실패 후 자동 재시도로 정상 청산 완료. "
                    f"초기 {initial_position} → 1차 후 {post_position} → 재시도 후 {post_retry}."
                ),
                event_payload={
                    "strategy_id": strategy.id,
                    "initial_position": str(initial_position),
                    "post_position_after_first": str(post_position),
                    "post_position_after_retry": str(post_retry),
                },
            ))
            self.db.commit()
            return

        # 재시도도 실패 → 분기별 fail-handler
        self._handle_close_verify_failure(
            strategy,
            initial_position=initial_position,
            post_position=post_retry,
            requested_close_qty=requested_close_qty,
            retry_error=None,
            is_full_close=is_full_close,
        )

    def _handle_close_verify_failure(
        self,
        strategy,
        *,
        initial_position: Decimal,
        post_position: Decimal,
        requested_close_qty: Decimal,
        retry_error: str | None,
        is_full_close: bool,
    ) -> None:
        """검증 + 재시도 모두 실패 시 분기 처리.

        - is_full_close=True: status STOPPING → MANUAL_CLEANUP_REQUIRED 전환 + 텔레그램
        - is_full_close=False (TP 부분 청산): status 변경 X, 알림 + RiskEvent 만
          이유: `_execute_take_profit` 가 호출 후 status TP_N_DONE_PARTIAL 로 덮어쓰므로
          status MANUAL_CLEANUP_REQUIRED 로 set 해도 무효화 (race). 부분 청산은 다음 cycle
          에서 자연 재평가 + 사장님 인지로 처리.
        """
        if is_full_close:
            self._promote_to_manual_cleanup(
                strategy,
                initial_position=initial_position,
                post_position=post_position,
                requested_close_qty=requested_close_qty,
                retry_error=retry_error,
            )
        else:
            self._notify_partial_close_verify_failed(
                strategy,
                initial_position=initial_position,
                post_position=post_position,
                requested_close_qty=requested_close_qty,
                retry_error=retry_error,
            )

    def _promote_to_manual_cleanup(
        self,
        strategy,
        *,
        initial_position: Decimal,
        post_position: Decimal,
        requested_close_qty: Decimal,
        retry_error: str | None,
    ) -> None:
        """전량 청산 검증 실패 — MANUAL_CLEANUP_REQUIRED 전환 + 텔레그램 CRITICAL + RiskEvent."""
        actual_reduction = initial_position - post_position
        logger.critical(
            "emergency_close 재시도 후에도 실패 — MANUAL_CLEANUP_REQUIRED: "
            "strategy=%s initial=%s post=%s reduced=%s (목표 %s)",
            strategy.id, initial_position, post_position, actual_reduction, requested_close_qty,
        )
        strategy.status = MANUAL_CLEANUP_REQUIRED
        title = (
            f"🔴 [긴급] 청산 검증 실패 (자동 재시도 후) — #{strategy.id} {strategy.symbol} {strategy.side}"
        )
        retry_status_line = (
            f"  재시도 결과: 발송 실패 ({retry_error})"
            if retry_error
            else f"  재시도 후 거래소 qty: {post_position}"
        )
        body = (
            f"⚠️ 강제 청산 1차 발송 + 자동 재시도 1회 모두 검증 실패.\n"
            f"  발송 전 거래소 qty: {initial_position}\n"
            f"  요청 청산 qty: {requested_close_qty}\n"
            f"{retry_status_line}\n"
            f"  최종 감소량: {actual_reduction} (목표 {requested_close_qty})\n\n"
            f"거래소가 자동 재시도에도 청산을 거절하거나 부분 체결 후 정지함. "
            f"reduceOnly 거절 (-2022) / 마진 부족 (-2027) / 거래소 내부 이슈 의심.\n\n"
            f"status: STOPPING → MANUAL_CLEANUP_REQUIRED 전환됨. "
            f"자동 STOPPED 전환 차단 — 사장님 명시적 처리 필요.\n\n"
            f"조치:\n"
            f"  1) 대시보드의 「🛑 재시도」 추가 시도\n"
            f"  2) 실패 시 Binance 거래소 UI 에서 직접 포지션 청산\n"
            f"  3) 완료 후 대시보드에서 「✅ 수동 청산 처리 완료」 클릭"
        )
        self.db.add(RiskEvent(
            strategy_instance_id=strategy.id,
            event_type="EMERGENCY_CLOSE_VERIFY_FAILED",
            severity="CRITICAL",
            title=title,
            message=body,
            event_payload={
                "strategy_id": strategy.id,
                "initial_position": str(initial_position),
                "requested_close_qty": str(requested_close_qty),
                "post_position": str(post_position),
                "actual_reduction": str(actual_reduction),
                "expected_reduction": str(requested_close_qty),
                "retry_attempted": True,
                "retry_error": retry_error,
            },
        ))
        try:
            from app.services.notification_service import NotificationService
            NotificationService(self.db).send_system_alert(title=title, body=body)
        except Exception as e:
            logger.warning("MANUAL_CLEANUP_REQUIRED 텔레그램 알림 실패: %s", e)
        self.db.commit()

    def _notify_partial_close_verify_failed(
        self,
        strategy,
        *,
        initial_position: Decimal,
        post_position: Decimal,
        requested_close_qty: Decimal,
        retry_error: str | None,
    ) -> None:
        """부분 청산 (TP) 검증 실패 — 알림 + RiskEvent (status 변경 안 함).

        TP 부분 청산이 의도된 비율로 안 줄었어도 `_execute_take_profit` 의 status 전환
        로직 (TP_N_DONE_PARTIAL) 이 진행되어 strategy 는 계속 active. 다음 cycle 에서
        잔량 + 마크 가격 기준 재평가 — 다음 TP 임계 도달 시 자연 재시도. status 변경
        은 race 유발하므로 절대 하지 않음.

        사장님 인지가 핵심 — 텔레그램으로 알려서 reconcile 의 qty mismatch 가드도
        함께 보고 수동 조치 가능.
        """
        actual_reduction = initial_position - post_position
        logger.warning(
            "TP/부분 청산 검증 실패 (재시도 후): strategy=%s initial=%s post=%s reduced=%s (목표 %s)",
            strategy.id, initial_position, post_position, actual_reduction, requested_close_qty,
        )
        title = (
            f"⚠️ TP/부분 청산 검증 실패 — #{strategy.id} {strategy.symbol} {strategy.side}"
        )
        retry_status_line = (
            f"  재시도 결과: 발송 실패 ({retry_error})"
            if retry_error
            else f"  재시도 후 거래소 qty: {post_position}"
        )
        body = (
            f"⚠️ TP 부분 청산 1차 발송 + 자동 재시도 1회 모두 검증 실패.\n"
            f"  발송 전 거래소 qty: {initial_position}\n"
            f"  요청 청산 qty: {requested_close_qty}\n"
            f"{retry_status_line}\n"
            f"  실제 감소량: {actual_reduction} (목표 {requested_close_qty})\n\n"
            f"거래소가 부분 청산을 거절하거나 부분만 체결됨. status 는 변경 안 됨 — "
            f"strategy 는 계속 active. 다음 cycle 에서 잔량 기준 자연 재평가.\n\n"
            f"조치:\n"
            f"  1) 다음 cycle 자동 재평가 확인 (1~2분)\n"
            f"  2) 안 풀리면 「🛑 긴급 종료」 로 전량 청산 (재검증 + 재시도 자동 적용)\n"
            f"  3) 또는 Binance UI 에서 직접 처리"
        )
        self.db.add(RiskEvent(
            strategy_instance_id=strategy.id,
            event_type="PARTIAL_CLOSE_VERIFY_FAILED",
            severity="WARN",
            title=title,
            message=body,
            event_payload={
                "strategy_id": strategy.id,
                "initial_position": str(initial_position),
                "requested_close_qty": str(requested_close_qty),
                "post_position": str(post_position),
                "actual_reduction": str(actual_reduction),
                "retry_attempted": True,
                "retry_error": retry_error,
                "status_unchanged_reason": "TP partial — _execute_take_profit overwrites status",
            },
        ))
        try:
            from app.services.notification_service import NotificationService
            NotificationService(self.db).send_system_alert(title=title, body=body)
        except Exception as e:
            logger.warning("부분 청산 검증 실패 알림 실패: %s", e)
        self.db.commit()

    def cancel_exchange_order(self, *, symbol: str, order_id: int | None = None, orig_client_order_id: str | None = None) -> dict:
        return self.client.cancel_order(symbol=symbol, order_id=order_id, orig_client_order_id=orig_client_order_id)

    def add_position_margin(self, strategy_id: int, *, amount: Decimal) -> dict:
        """ISOLATED 모드 포지션에 증거금 추가.

        검증:
        - strategy 존재 + 포지션 보유 (qty != 0)
        - amount > 0
        - 거래소 호출 실패 시 명확한 에러 메시지 (CROSS 모드면 -4046 에러)

        성공 시 RiskEvent + Telegram 알림 발송.
        """
        if amount is None or amount <= 0:
            raise ValueError(f"증거금 추가 금액은 양수여야 합니다 (입력: {amount})")
        strategy = self.strategy_repo.get_strategy(strategy_id)
        if not strategy:
            raise ValueError("Strategy not found")
        current_qty = abs(Decimal(str(strategy.current_position_qty or 0)))
        if current_qty == 0:
            raise ValueError(
                f"포지션 없음 (qty=0) — 증거금 추가 불가. "
                f"strategy={strategy.id} status={strategy.status}"
            )
        # 🚨 2026-06-29 v53 사장님 critical fix (#237 SLXUSDT 1539 USDT 손실!):
        # 사전 ISOLATED 검증 = CROSS 시 = 즉시 명확 안내!
        # = 옛 silent bug = 사장님 = 같은 -4050 에러 15회 반복!
        try:
            positions = self.client.get_position_info(symbol=strategy.symbol)
            for p in (positions if isinstance(positions, list) else [positions]):
                margin_type = (p.get('marginType') or '').upper()
                if margin_type == 'CROSS':
                    raise ValueError(
                        f"❌ {strategy.symbol} 포지션 = CROSS 모드 = 증거금 추가 불가!\n"
                        f"💡 사장님 즉시 조치:\n"
                        f"   1. Binance 앱 = {strategy.symbol} 포지션!\n"
                        f"   2. = 마진 모드 = ISOLATED 변경!\n"
                        f"   3. = 다시 증거금 추가!\n"
                        f"   = 사장님 #237 SLXUSDT 1539 USDT 손실 영구 차단! (v53)"
                    )
                break  # 첫 포지션만 검증 (= 충분!)
        except ValueError:
            raise  # ISOLATED 검증 실패 = 사장님 안내!
        except Exception as e:
            # 검증 자체 실패 = warning 만 + 계속! (= 거래소 API 일시 장애 가능!)
            logger.warning("[v53] add_position_margin ISOLATED 검증 실패 (계속!): strategy=%s error=%s",
                           strategy.id, e)
        try:
            response = self.client.add_position_margin(
                symbol=strategy.symbol,
                position_side=strategy.side,  # hedge mode: LONG/SHORT
                amount=str(amount.quantize(Decimal("0.00000001"))),
                margin_type=1,  # 1 = add
            )
        except Exception as e:
            err_msg = str(e)
            # 흔한 에러 친절 매핑
            # 2026-05-06 사용자 보고 fix: -4096 도 동일 의미 매핑.
            # -4046: "No need to change margin type" (이미 같은 모드)
            # -4096: "Add margin only support for isolated position" (CROSS 거부 — 가장 일반적)
            # "isolated" / "marginType" / "CROSS" 키워드 fallback.
            if (
                "-4046" in err_msg or "-4096" in err_msg
                or "marginType" in err_msg.lower() or "CROSS" in err_msg.upper()
                or "isolated" in err_msg.lower()
            ):
                hint = (
                    " (CROSS 모드 포지션은 증거금 직접 추가 불가. "
                    "→ Binance UI 에서 해당 심볼을 ISOLATED 모드로 변경하거나, "
                    "현재 포지션을 종료 후 신규 strategy 시작 시 ISOLATED 로 진입하세요. "
                    "포지션 보유 중엔 마진 모드 변경 불가)"
                )
            elif "-2027" in err_msg or "margin balance" in err_msg.lower():
                hint = " (지갑 잔액 부족 — Binance 계정에 USDT 입금 필요)"
            else:
                hint = ""
            logger.error(
                "add_position_margin failed: strategy=%s symbol=%s amount=%s error=%s",
                strategy.id, strategy.symbol, amount, e,
            )
            self.db.add(RiskEvent(
                strategy_instance_id=strategy.id,
                event_type="ADD_MARGIN_FAILED",
                severity="ERROR",
                title="🛡 증거금 추가 실패",
                message=f"symbol={strategy.symbol} amount={amount} error={e}{hint}",
                event_payload={"amount": str(amount), "error": str(e)},
            ))
            self.db.commit()
            capture_strategy_event(
                "add_position_margin failed",
                level="error",
                strategy_id=strategy.id, symbol=strategy.symbol, side=strategy.side,
                account_id=strategy.exchange_account_id, error=e,
                extras={"amount": str(amount)},
                tags={"event_type": "ADD_MARGIN_FAILED"},
            )
            raise ValueError(f"증거금 추가 실패: {e}{hint}") from e

        # 성공 — RiskEvent + Telegram 알림
        self.db.add(RiskEvent(
            strategy_instance_id=strategy.id,
            event_type="ADD_MARGIN_SUCCESS",
            severity="INFO",
            title="🛡 증거금 추가 완료",
            message=(
                f"{strategy.symbol} {strategy.side} 포지션에 {amount} USDT 추가 — "
                f"청산가 완화 효과."
            ),
            event_payload={
                "amount": str(amount),
                "exchange_response": response,
            },
        ))
        self.db.commit()
        # Telegram (실패해도 거래 흐름 영향 없음)
        try:
            from app.services.notification_service import NotificationService
            NotificationService(self.db).send_margin_added_alert(
                strategy_instance_id=strategy.id,
                symbol=strategy.symbol,
                side=strategy.side,
                amount=amount,
            )
        except Exception:
            pass
        return response

    def _place_stage_entry_order(self, strategy, stage_plan, *, force_market: bool = False) -> Order:
        self._assert_symbol_allowed(strategy)   # 🚫 Fix 303
        # 🌟 2026-08-08 v130 사장님: 시작가 없으면 (start_price=None) = MARKET 진입!
        #   trigger_price=None → MARKET (현재가 즉시 진입!)
        #   trigger_price=값 → LIMIT (기존 로직!)
        # 🚨 Fix 260: force_market=True 면 trigger_price 가 있어도 MARKET.
        #   「정점-주춤」 진입은 mark 가 trigger 반대편이라 LIMIT 이면 미체결인데
        #   단계만 소진된다 (trigger_next_stage docstring 참조).
        side = "BUY" if strategy.side == "LONG" else "SELL"
        position_side = strategy.side
        client_order_id = self._new_client_order_id(strategy.symbol, f"ENTRY{stage_plan.stage_no}")
        # trigger_price 없음 = MARKET!
        if stage_plan.trigger_price is None or force_market:
            current_price = self._fetch_current_mark_price(strategy.symbol)
            # ══════════════════════════════════════════════════════════════
            # 🚨 Fix 130 (2026-08-26): MARKET 진입은 「발주 시점 가격」으로 수량 재계산
            #
            # 사장님 질문: "단계별 지정한 금액에 포지션진입에 문제없는거지?"
            # 검증 결과 = MARKET 경로만 문제. 두 가지가 겹쳐 있었다:
            #
            #  (1) planned_qty 는 「전략 생성 시점 가격」으로 한 번 계산해 DB 에 고정된다
            #      (strategy_calculator.py:384). MARKET 은 「현재가」에 체결되므로
            #      체결가가 계획가보다 X% 높으면 실제 증거금도 정확히 X% 더 들어간다.
            #      예) 300 USDT 지정, 계획가 0.5000 → qty 3000 고정.
            #          체결가 0.5150(+3%) → 실제 증거금 309 USDT (+9)
            #      급등 종목 자동 진입은 수 초 사이 변동이 커서 이 오차가 실제로 발생한다.
            #
            #  (2) LIQUIDATION_BUFFER 단계는 planned_qty 가 아예 None 이다
            #      (strategy_calculator.py:274 — 청산가 산출 시점에 채우기로 하고 비워둠).
            #      옛 코드는 여기서 ValueError → 그 단계 금액이 「한 푼도」 안 들어갔다.
            #      Fix 113 으로 게이트를 통과시켜도 발주 단계에서 죽고 있었다.
            #
            # 해법: planned_capital 기준으로 현재가에 맞춰 재계산.
            #   (enter_stage_at_market():1105-1109 이 이미 쓰는 정확한 방식과 동일)
            # ══════════════════════════════════════════════════════════════
            _qty = None
            if stage_plan.planned_capital is not None and current_price and current_price > 0:
                try:
                    _lev = Decimal(str(strategy.leverage or 1))
                    _cap = Decimal(str(stage_plan.planned_capital))
                    _qty = self._floor_qty_to_step(
                        strategy.symbol, (_cap * _lev) / Decimal(str(current_price)),
                    )
                    if _qty and _qty > 0:
                        if stage_plan.planned_qty is not None:
                            logger.info(
                                "[Fix130] stage%s %s MARKET 수량 재계산: %s → %s "
                                "(capital=%s lev=%s 현재가=%s) = 지정 금액 정확히 반영",
                                stage_plan.stage_no, strategy.symbol,
                                stage_plan.planned_qty, _qty, _cap, _lev, current_price,
                            )
                        else:
                            logger.info(
                                "[Fix130] stage%s %s planned_qty 없음(LIQUIDATION_BUFFER 등) → "
                                "capital=%s 기준 산출: qty=%s @ %s",
                                stage_plan.stage_no, strategy.symbol, _cap, _qty, current_price,
                            )
                        stage_plan.planned_qty = _qty      # 이후 로직/기록이 실제 수량을 보게
                    else:
                        _qty = None
                except Exception as _qe:
                    logger.warning(
                        "[Fix130] stage%s 수량 재계산 실패 → 기존 planned_qty 사용: %s",
                        stage_plan.stage_no, _qe,
                    )
                    _qty = None
            if _qty is None:
                if stage_plan.planned_qty is None:
                    raise ValueError(
                        f"Stage {stage_plan.stage_no} planned_qty is missing "
                        f"(planned_capital={stage_plan.planned_capital}, price={current_price})"
                    )
                _qty = Decimal(str(stage_plan.planned_qty))
            stage_plan.planned_qty = _qty
            # preflight 검증
            self._preflight_entry_market_check(
                strategy, qty=Decimal(str(stage_plan.planned_qty)),
                current_price=current_price, purpose=f"stage{stage_plan.stage_no}_market",
            )
            payload = {"symbol": strategy.symbol, "side": side, "positionSide": position_side, "type": "MARKET", "quantity": str(stage_plan.planned_qty), "newClientOrderId": client_order_id}
            adapter = self.execution_router.route_for_type(payload["type"])
            response = adapter.place_order(payload)
            order = Order(strategy_instance_id=strategy.id, stage_no=stage_plan.stage_no, purpose="ENTRY", symbol=strategy.symbol, side=side, position_side=position_side, order_type="MARKET", client_order_id=client_order_id, exchange_order_id=response.get("orderId"), trigger_price=None, price=None, orig_qty=stage_plan.planned_qty, executed_qty=Decimal(str(response.get("executedQty", "0"))), avg_price=Decimal(str(response.get("avgPrice"))) if response.get("avgPrice") else None, status=response.get("status", "NEW"), raw_request=payload, raw_response=response)
            self.order_repo.create(order)
            # 🎯 Agent 검증 fix (2026-08-22): self_check 무결성 = trigger_price 복원!
            # auto_bb_breakdown에서 stage1.trigger_price=None으로 MARKET 강제한 경우!
            # self_check_worker line 110-118: is_triggered=True AND trigger_price=None → alert!
            # Fix: fill 후 = trigger_price를 avg_price (or current)로 복원!
            try:
                _fill = response.get("avgPrice") or current_price
                if _fill and stage_plan.trigger_price is None:
                    stage_plan.trigger_price = Decimal(str(_fill))
                    self.db.commit()
            except Exception as _restore_e:
                logger.debug("trigger_price 복원 실패 (fail-open): %s", _restore_e)
            logger.info("[stage_entry v130] MARKET 진입 완료: strategy=%s stage=%s qty=%s @ current=%s", strategy.id, stage_plan.stage_no, stage_plan.planned_qty, current_price)
            return order
        # trigger_price 있음 = 기존 LIMIT 로직!
        # Fix 130: MARKET 분기로 옮긴 planned_qty 검사를 LIMIT 경로에도 유지.
        #   LIMIT 은 trigger_price 에 체결되고 planned_qty 도 그 가격으로 계산됐으므로
        #   재계산하지 않는다 (= 지정 금액 그대로가 이미 맞다).
        if stage_plan.planned_qty is None:
            raise ValueError(f"Stage {stage_plan.stage_no} planned_qty is missing")
        payload = {"symbol": strategy.symbol, "side": side, "positionSide": position_side, "type": "LIMIT", "quantity": str(stage_plan.planned_qty), "price": str(stage_plan.trigger_price), "timeInForce": "GTC", "newClientOrderId": client_order_id}
        adapter = self.execution_router.route_for_type(payload["type"])
        response = adapter.place_order(payload)
        order = Order(strategy_instance_id=strategy.id, stage_no=stage_plan.stage_no, purpose="ENTRY", symbol=strategy.symbol, side=side, position_side=position_side, order_type="LIMIT", time_in_force="GTC", client_order_id=client_order_id, exchange_order_id=response.get("orderId"), trigger_price=stage_plan.trigger_price, price=stage_plan.trigger_price, orig_qty=stage_plan.planned_qty, executed_qty=Decimal(str(response.get("executedQty", "0"))), avg_price=Decimal(str(response.get("avgPrice"))) if response.get("avgPrice") else None, status=response.get("status", "NEW"), raw_request=payload, raw_response=response)
        self.order_repo.create(order)
        return order

    # 2026-05-04 (사용자 요청): 수동 「▶ 다음 단계」 = 시장가 즉시 진입.
    # 기존 trigger_next_stage 는 LIMIT @ trigger_price 라서 자동 워커와 동일 — 수동의 의미 없음.
    # 새 메서드: 현재가에 MARKET 주문 + planned_capital 기준 수량 재계산 + stage_plan.is_triggered=True.
    def enter_stage_at_market(self, strategy_id: int, stage_no: int, *, origin: str = "auto") -> Order:   # ⛔ Fix 371: ▶ 버튼만 "manual"
        """수동 ▶: 트리거 비율 무시, planned_capital 로 현재가 시장가 즉시 진입.

        검증/효과:
        - kill-switch 차단 (trigger_next_stage 동일)
        - stage_plan 존재 + is_triggered=False
        - 거래소 ticker 에서 현재가 조회 → qty = planned_capital × leverage / current_price (step_size 절사)
        - MARKET 주문 (price 필드 없음, GTC 무관)
        - stage_plan.is_triggered = True (trigger_price 무시 표시)
        - strategy.current_stage = stage_no, status = STAGE{n}_OPEN_PENDING
        """
        strategy = self.strategy_repo.get_strategy(strategy_id)
        if not strategy:
            raise ValueError("Strategy not found")
        # 🚨 2026-07-24 v127 CRITICAL fix: STOPPING/TERMINAL race 방지!
        #   옛 silent bug: 자동 진입 중 사장님이 「⛔ 긴급 종료」 → STOPPING 마킹 →
        #   → 하지만 이미 발송된 LIMIT 응답 도착 시 status = STAGE_N_OPEN_PENDING 로 overwrite!
        #   = 사장님 종료 명령이 조용히 무시됨! (사장님 화면 = 진입중 표시)
        #   fix: fresh reload + terminal/stopping 검증!
        _status_upper = (strategy.status or "").upper()
        from app.core.strategy_status import TERMINAL_STATUSES as _TERM
        if _status_upper in set(_TERM) | {"STOPPING", "MANUAL_CLEANUP_REQUIRED"}:
            raise ValueError(
                f"Strategy #{strategy_id} status={strategy.status} (종료 요청 감지) — stage {stage_no} 진입 차단! "
                f"사장님 종료 명령 우선 (v127 race 방지)."
            )
        if AccountKillSwitchService(self.db).is_enabled(strategy.exchange_account_id):
            raise ValueError(
                f"Account kill-switch is enabled; stage {stage_no} entry blocked. "
                "Kill-switch 를 해제한 후 재시도하세요."
            )
        _halt371.check_order(self.db, strategy, action=f"시장가 단계{stage_no}",
                             manual_action=_halt371.is_manual_action(origin), manual_only=True)   # ⛔ Fix 371 (반전 워커 등 자동 호출 차단)
        stage_plan = next((p for p in strategy.stage_plans if p.stage_no == stage_no), None)
        # 🌟 2026-08-06 v130 사장님 fix: 미세팅 단계 = 마지막 stage_plan의 자본 재사용!
        #   옛: stage_plan 없으면 400 에러!
        #   신: 사장님이 1단계만 세팅 후 ▶ 클릭 = 그 자본으로 강제 진입!
        if not stage_plan:
            _prev_plans = [p for p in strategy.stage_plans if p.planned_capital is not None]
            if _prev_plans:
                _last_plan = max(_prev_plans, key=lambda p: p.stage_no)
                logger.info(
                    "[trigger_next v130] Stage %s plan 없음 = 마지막 plan (stage=%s, capital=%s) 재사용!",
                    stage_no, _last_plan.stage_no, _last_plan.planned_capital,
                )
                stage_plan = _last_plan  # 임시 재사용 (Order 생성 시 stage_no만 override)
            else:
                raise ValueError(f"Stage {stage_no} plan not found + fallback plan도 없음!")
        if stage_plan.planned_capital is None:
            raise ValueError(f"Stage {stage_no} planned_capital is missing")
        # 2026-05-06 (사용자 결정): 모든 거래 ISOLATED. 빈 포지션이면 변경, 보유 중이면 noop.
        self.ensure_isolated_margin(strategy)
        # 현재가 조회 + 수량 계산
        current_price = self._fetch_current_mark_price(strategy.symbol)
        leverage = Decimal(str(strategy.leverage or 1))
        capital = Decimal(str(stage_plan.planned_capital))
        raw_qty = (capital * leverage) / current_price
        qty = self._floor_qty_to_step(strategy.symbol, raw_qty)
        if qty <= 0:
            raise ValueError(
                f"계산된 수량이 0 — capital={capital} USDT, current_price={current_price}, leverage={leverage}x. "
                "더 큰 자본 입력 필요."
            )
        # ✂️ Fix 305: 수동 「▶ 다음 단계」도 자동과 **같은 정리**를 거친다.
        #   여기를 빠뜨리면 사장님이 손으로 누른 단계만 물타기가 된다
        #   (「게이트는 있는데 한 경로가 안 부른다」 — 이 저장소의 반복 사고).
        self._trim_before_stage(strategy, stage_no, auto=False)   # Fix 363b: 사장님 「▶ 다음단계」 수동 = 이익 중이어도 진행

        # Phase 3 (2026-05-21 사장님 요구): 사전 마진 검증 — -2027 거래소 거절 사전 차단.
        self._preflight_entry_market_check(
            strategy, qty=qty, current_price=current_price,
            purpose=f"manual_stage_trigger_{stage_no}",
        )
        order = self._place_market_entry(
            strategy,
            stage_no=stage_no,
            qty=qty,
            current_price=current_price,
            suffix=f"ENTRY{stage_no}M",  # M = market
        )
        # stage_plan 갱신: trigger 비율 무시 → is_triggered=True 마킹.
        stage_plan.is_triggered = True
        strategy.current_stage = stage_no
        if 2 <= stage_no <= 10:
            strategy.status = f"STAGE{stage_no}_OPEN_PENDING"
        elif stage_no == 1:
            strategy.status = "STAGE1_OPEN_PENDING"
        self.db.commit()
        self.db.refresh(order)
        # 2026-05-12 fix (사용자 #21 SAGAUSDT 4단계 보고): 「수동 ▶ 다음 단계 진입」 에서
        # additional_margin_usdt 자동 투입 코드 누락. start_stage1 + stage_trigger_worker
        # 두 자동 경로엔 있는데 수동만 빠져 사용자가 설정한 증거금이 안 들어감. 동일 패턴 추가.
        # 실패해도 entry 는 정상 (try/except + RiskEvent 기록).
        add_m = stage_plan.additional_margin_usdt
        if add_m and Decimal(str(add_m)) > 0:
            try:
                self.add_position_margin(strategy.id, amount=Decimal(str(add_m)))
                logger.info(
                    f"[manual ▶] additional margin +{add_m} USDT applied to #{strategy.id} stage{stage_no}"
                )
            except Exception as e:
                logger.warning(
                    f"[manual ▶] additional margin failed for #{strategy.id} stage{stage_no}: {e}"
                )
                # entry 자체는 정상 — 사용자에게 알림 (수동 보충 안내).
                try:
                    from app.services.notification_service import NotificationService
                    NotificationService(self.db).send_system_alert(
                        title=f"⚠️ [추가 증거금 실패 — 수동진입] #{strategy.id} {strategy.symbol} 단계{stage_no}",
                        body=(
                            f"수동 ▶ {stage_no}단계 entry 는 정상. 그러나 추가 증거금 {add_m} USDT 투입 실패.\n"
                            f"원인: {e}\n\n"
                            "💡 수동 보충: 「💰 증거금 추가」 버튼 또는 Binance UI 에서 직접 증거금 추가."
                        ),
                    )
                except Exception:
                    pass
        return order

    # 2026-05-04 (사용자 요청): 「💉 포지션 추가」 — ad-hoc 자유 금액 진입.
    # stage_plans 와 무관하게 사용자가 즉시 추가 자본 투입.
    # MARKET (현재가) 또는 LIMIT (지정가) 선택. stream_service 가 평단/qty 자동 갱신.
    def add_position_now(
        self,
        strategy_id: int,
        *,
        amount_usdt: Decimal,
        order_type: str,
        limit_price: Decimal | None = None,
        mode: str = "reset",
        cap_loss: bool = False,
        origin: str = "auto",   # ⛔ Fix 371: 「💉 포지션 추가」 엔드포인트만 "manual" — 그 밖(워커)은 자동
    ) -> Order:
        """사용자 지정 USDT 금액으로 즉시 포지션 추가.

        Args:
            amount_usdt: 추가 자본 (margin, USDT). 양수.
            order_type: "MARKET" 또는 "LIMIT".
            limit_price: order_type=LIMIT 일 때 지정가. MARKET 이면 무시.
            cap_loss: 🚨 Fix 269 — True 면 추가 직후 force_sl_roi_override 를 낮춰
                「손절 시 잃는 USDT」를 추가 전과 같게 유지한다.
                실측: 추가 없음 건당 -13.28 / 추가 1회 -42.92 / 2회 -64.27.
                자동 워커는 True, 사장님 수동 「💉 포지션 추가」는 False(의도적 증액).
            mode: 🌟 2026-07-01 사장님 헌법 51 (옵션 A!):
                - "preserve" = 청산 방지 모드 (평단 + qty + total_capital 갱신, TP/SL 유지!)
                - "reset" = 신 진입 모드 (= default!) (TP/SL 초기화 = TP1 부터 다시!)

        효과:
            - qty = amount_usdt × leverage / price (MARKET 은 현재가, LIMIT 은 지정가)
            - 주문 발송 (MARKET 또는 LIMIT GTC)
            - stage_no=NULL (ad-hoc 표시), purpose='ENTRY'
            - 체결 시 stream_service 가 strategy.current_position_qty/avg_entry_price 자동 갱신
            - mode='reset' 시: status = STAGE{n}_OPEN + max_profit_pct = None
            - mode='preserve' 시: 옛 TP/SL 그대로 유지
        """
        strategy = self.strategy_repo.get_strategy(strategy_id)
        if not strategy:
            raise ValueError("Strategy not found")
        if AccountKillSwitchService(self.db).is_enabled(strategy.exchange_account_id):
            raise ValueError(
                "Account kill-switch is enabled; new position entry blocked. "
                "Kill-switch 를 해제한 후 재시도하세요."
            )
        _manual371 = _halt371.is_manual_action(origin)
        _halt371.check_order(self.db, strategy, action="포지션 추가", manual_action=_manual371, manual_only=origin != EXTEND_ORIGIN)   # ⛔ Fix 371 · Fix 548: 계획된 확장은 진입과 같은 규칙(그 가족이 켜져 있을 때만)
        if amount_usdt is None or Decimal(str(amount_usdt)) <= 0:
            raise ValueError(f"amount_usdt must be > 0, got {amount_usdt}")
        order_type_u = (order_type or "").upper()
        if order_type_u not in ("MARKET", "LIMIT"):
            raise ValueError(f"order_type must be MARKET or LIMIT, got {order_type}")
        # 2026-05-06 (사용자 결정): 모든 거래 ISOLATED. 빈 포지션이면 변경, 보유 중이면 noop.
        self.ensure_isolated_margin(strategy)
        # 가격 결정
        if order_type_u == "LIMIT":
            if limit_price is None or Decimal(str(limit_price)) <= 0:
                raise ValueError("LIMIT 주문에는 limit_price (양수) 가 필요합니다")
            ref_price = Decimal(str(limit_price))
            # 🌟 2026-07-24 v128 사장님 결정: 미체결 LIMIT 제한 완전 제거!
            #   v127 = 「1개만 허용」 = 사장님 반대 = 「여러 미체결 = 정상 운영!」
            #   사장님 사상: 여러 가격에 미리 예약 → 어떤 가격 도달해도 자동 진입!
            #   = 유연한 운영 = 자본 blow-out 걱정 → preflight 검증 (availableBalance) 로 방지!
            #   기존 미체결 = 로그만 남기고 진행!
            from app.models.order import Order as _OrdM
            from sqlalchemy import and_ as _andM
            _pending_count = self.db.query(_OrdM).filter(
                _andM(
                    _OrdM.strategy_instance_id == strategy.id,
                    _OrdM.stage_no.is_(None),
                    _OrdM.purpose == "ENTRY",
                    _OrdM.order_type == "LIMIT",
                    _OrdM.status.in_(["NEW", "PARTIALLY_FILLED"]),
                )
            ).count()
            if _pending_count > 0:
                logger.info(
                    "[add_position v128 사장님 자율] 기존 미체결 ad-hoc LIMIT %s개 존재 = 신 추가 허용 (사장님 사상)!",
                    _pending_count,
                )
        else:
            ref_price = self._fetch_current_mark_price(strategy.symbol)
        # 수량 계산
        leverage = Decimal(str(strategy.leverage or 1))
        amount = Decimal(str(amount_usdt))
        raw_qty = (amount * leverage) / ref_price
        qty = self._floor_qty_to_step(strategy.symbol, raw_qty)
        if qty <= 0:
            raise ValueError(
                f"계산된 수량이 0 — amount={amount} USDT, price={ref_price}, leverage={leverage}x. "
                "더 큰 자본 입력 필요."
            )
        if order_type_u == "MARKET":
            # Phase 3 (2026-05-21): 사전 마진 검증 — -2027 사전 차단.
            self._preflight_entry_market_check(
                strategy, qty=qty, current_price=ref_price, purpose="add_position_market",
            )
            order = self._place_market_entry(
                strategy,
                stage_no=None,  # ad-hoc — stage_no 없음
                qty=qty,
                current_price=ref_price,
                suffix="ADHOC_M" if _manual371 else "ADHOC_AM",   # Fix 371b: 자동 추가는 ADHOC_AM — 손실 원인 학습이 주문만으로 출처를 가른다
            )
        else:
            # 🚨 2026-07-24 v127 CRITICAL fix: LIMIT 도 preflight 검증!
            #   옛 silent bug: LIMIT 경로는 preflight 없음 → Binance -2019 → 502 에러 (친절 X)
            #   fix: LIMIT 도 ISOLATED 모드 = 즉시 initial_margin lock → 사전 검증 필수!
            self._preflight_entry_market_check(
                strategy, qty=qty, current_price=ref_price, purpose="add_position_limit",
            )
            order = self._place_limit_entry(
                strategy,
                stage_no=None,  # ad-hoc
                qty=qty,
                limit_price=ref_price,
                suffix="ADHOC_L" if _manual371 else "ADHOC_AL",   # Fix 371b
            )
        # 🌟 2026-07-01 사장님 critical 헌법 51 영구 (옵션 A — 2 모드!):
        # 사장님 사상: 「💉 포지션 추가」 = 2가지 의도 = 사장님 자율 선택!
        #   - mode='preserve' (청산 방지): 평단 + qty + total_capital 갱신, TP/SL 유지!
        #   - mode='reset'    (신 진입,default): TP/SL 초기화 = TP1 부터 다시 시작!
        # 사장님 명시: "익절중 이든지 손실중에 포지션이 추가되면 익절과 강제청산이 초기화 되어야 할것 같아.
        #              새로 포지션이 진입한것 처럼 TP1 단계부터 다시 시작해야 할것 같아"
        mode_normalized = (mode or "reset").lower()
        if mode_normalized not in ("preserve", "reset"):
            mode_normalized = "reset"  # 알 수 없는 값 = default!
        # 🚨 2026-07-24 v127 HIGH fix: LIMIT + reset = 즉시 리셋 X (체결 시 이연)!
        #   옛 silent bug: LIMIT 발송 즉시 max_profit_pct/peak 리셋 → LIMIT 미체결/취소 시 리셋 낭비!
        #   = TRAILING 옛 peak 소실 = 사장님 자율 운영 진행 백지화 = 실 손실!
        #   fix: MARKET 만 즉시 리셋 (=체결 확정). LIMIT 은 체결 시점 이연 처리.
        #   현재 이연 처리 = 미구현 → 안전 옵션: LIMIT+reset 은 preserve 강제!
        if mode_normalized == "reset" and order_type_u == "LIMIT":
            logger.warning(
                "[add_position v127] LIMIT + reset = 즉시 리셋 위험 → preserve 강제! "
                "strategy=%s (사장님 opinion: LIMIT 체결 후 「↻ 설정만 수정」 사용 권장)",
                strategy.id,
            )
            mode_normalized = "preserve"
        if mode_normalized == "reset":
            try:
                cur_stage = strategy.current_stage or 1
                old_status = strategy.status
                new_status = f"STAGE{cur_stage}_OPEN"  # TP1 부터 다시 시작 가능!
                strategy.status = new_status
                old_max_profit = strategy.max_profit_pct
                strategy.max_profit_pct = None  # TRAILING peak 초기화!
                # 🚨 2026-07-24 v127 CRITICAL fix: Redis peak도 리셋!
                #   옛 silent bug: max_profit_pct만 리셋 → Redis stored는 옛 peak 유지!
                #   = TP3 재도달 시 = 옛 peak 기준 trailing 즉시 발동 = 전량 청산!
                #   = 사장님 「TP1부터 다시」 사상 완전 위반!
                try:
                    from app.core.redis_client import get_redis_client
                    _r = get_redis_client()
                    if _r:
                        _r.delete(f"strategy:{strategy.id}:peak_pnl_pct")
                except Exception as _re:
                    logger.warning(
                        "[add_position v127 reset] Redis peak 리셋 실패 (계속!): strategy=%s error=%s",
                        strategy.id, _re,
                    )
                old_crisis_done = strategy.crisis_first_tp_done_at
                strategy.crisis_first_tp_done_at = None
                from app.models.risk_event import RiskEvent
                self.db.add(RiskEvent(
                    strategy_instance_id=strategy.id,
                    event_type="ADD_POSITION_TP_RESET",
                    severity="INFO",
                    title="🚀 「💉 포지션 추가」 = 신 진입 모드 = TP/SL 초기화 (TP1 부터!)",
                    message=(
                        f"사장님 헌법 51 (mode=reset): 「💉 포지션 추가」 = 신 진입처럼!\n"
                        f"• 옛 status: {old_status} → 신: {new_status}\n"
                        f"• 옛 max_profit_pct: {old_max_profit} → 신: None\n"
                        f"• 옛 crisis_done: {old_crisis_done} → 신: None\n"
                        f"• 추가 자본: {amount_usdt} USDT, 추가 qty: {qty}\n"
                        f"💡 다음 TP1 가격 도달 = 자동 청산 = 사장님 단계별 익절 영구!"
                    ),
                    event_payload={
                        "strategy_id": strategy.id, "mode": "reset",
                        "old_status": old_status, "new_status": new_status,
                        "add_amount_usdt": str(amount_usdt), "add_qty": str(qty),
                    },
                ))
                logger.info(
                    "[add_position v53 mode=reset] #%s %s status %s→%s, TP reset!",
                    strategy.id, strategy.symbol, old_status, new_status,
                )
            except Exception as e:
                logger.error("[add_position v53 TP-RESET] FAILED for #%s: %s", strategy.id, e)
        else:  # mode='preserve'
            try:
                from app.models.risk_event import RiskEvent
                self.db.add(RiskEvent(
                    strategy_instance_id=strategy.id,
                    event_type="ADD_POSITION_PRESERVE",
                    severity="INFO",
                    title="🛡 「💉 포지션 추가」 = 청산 방지 모드 = TP/SL 유지!",
                    message=(
                        f"사장님 헌법 51 (mode=preserve): 평단만 개선 + TP/SL 유지!\n"
                        f"• status 유지: {strategy.status}\n"
                        f"• max_profit_pct 유지: {strategy.max_profit_pct}\n"
                        f"• 추가 자본: {amount_usdt} USDT, 추가 qty: {qty}\n"
                        f"💡 옛 TP 계속 진행 = 사장님 청산 방지 + 큰 qty 유지!"
                    ),
                    event_payload={
                        "strategy_id": strategy.id, "mode": "preserve",
                        "add_amount_usdt": str(amount_usdt), "add_qty": str(qty),
                    },
                ))
                logger.info(
                    "[add_position v53 mode=preserve] #%s %s status 유지, TP 유지!",
                    strategy.id, strategy.symbol,
                )
            except Exception as e:
                logger.error("[add_position v53 PRESERVE] FAILED for #%s: %s", strategy.id, e)

        # ═══════════════════════════════════════════════════════════════════
        # 🚨 Fix 157 (2026-08-26 사장님 실측): 포지션 추가가 total_capital 을
        #   갱신하지 않아 투입 자본이 과소 기록되고 있었다.
        #
        # 사장님 #1493 ZESTUSDT 실측:
        #   주문 = 10 + 300 + 300 = 610 USDT 투입 (qty 7857, 평단 0.15514657)
        #   그런데 total_capital = 324.32
        #
        # 「증거금 추가」(lifecycle.py:68-69)는 total_capital 을 올리는데
        # 「포지션 추가」는 올리지 않는 비대칭이었다.
        # 사장님 사상 capital = margin 이므로 300 을 투입하면 +300 이 맞다.
        #
        # 영향: 매매 자체(SL/ROI)는 avg_entry_price 기준이라 무관하지만,
        #   자본 노출 계산(calc_reserved_for_account)과 화면 표시가 틀어진다.
        #   = 사장님이 실제보다 적게 쓰고 있다고 오판할 수 있다.
        #
        # ⚠️ MARKET 만 즉시 반영한다. LIMIT 은 미체결/취소 가능성이 있어
        #   지금 올리면 과대 기록이 된다 (v127 이 mode 처리에서 얻은 교훈과 동일).
        # ═══════════════════════════════════════════════════════════════════
        if order_type_u == "MARKET":
            try:
                _prev_cap = Decimal(str(strategy.total_capital or 0))
                strategy.total_capital = _prev_cap + Decimal(str(amount_usdt))
                logger.info(
                    "[Fix157] #%s %s total_capital %.2f → %.2f (+%.2f 포지션 추가)",
                    strategy.id, strategy.symbol,
                    float(_prev_cap), float(strategy.total_capital), float(amount_usdt),
                )
            except Exception as _ce:
                logger.warning(
                    "[Fix157] #%s total_capital 갱신 실패 (주문은 정상): %s",
                    strategy.id, _ce,
                )

        # ══════════════════════════════════════════════════════════════
        # 🚨 Fix 269 (2026-09-01): 포지션 추가가 **손절 금액**을 키우지 않게 한다.
        #
        # 실측 (최근 3일, 종료 전략 151건):
        #     추가 없음   97건  건당 **-13.28**
        #     추가 1회    34건  건당 **-42.92**   (3.2배)
        #     추가 2회    15건  건당 **-64.27**   (4.8배)
        #     추가 7회     1건  건당 -724.80      (#1873, 자본 6,800)
        #
        # 원인은 산수다. 손절은 ROI(%) 기준인데 추가로 **자본이 커지면**
        # 같은 ROI 라도 손실 **금액**이 그만큼 커진다.
        #   #1890 SNXXUSDT: 1단계 자본 10 -> 이익 구간에서 300 두 번 추가 -> 610
        #     평단 12.67 -> 13.15 로 밀린 뒤 12.45 청산 = **-65.75**
        #     추가가 없었다면 -0.5 였다. **131배**.
        #
        # Fix 213 이 볼밴 분할에서 같은 사고를 잡았지만(피라미딩 제외), 나머지 경로는
        # 그대로였다. 여기서 막으면 add_position_now 를 쓰는 **모든 경로**가 보호된다
        # (헌법 6 = 한 곳에서 보장).
        #
        # cap_loss=True 면 추가 직후 force_sl_roi_override 를 낮춰
        # 「손절 시 잃는 USDT」를 추가 전과 같게 유지한다.
        #     이전 손실 = prev_capital x prev_roi / 100
        #     새 ROI   = 이전 손실 / new_capital x 100
        #
        # ⚠️ override 가 없으면(=전역 기본 손절) 건드리지 않는다 — 무엇을 고정할지
        #    기준이 없기 때문이다. 그 경우 로그로 알린다.
        # ══════════════════════════════════════════════════════════════
        if cap_loss:
            try:
                _prev_roi = strategy.force_sl_roi_override
                _new_cap = Decimal(str(strategy.total_capital or 0))
                _old_cap = _new_cap - Decimal(str(amount_usdt))
                if _prev_roi is None:
                    logger.warning(
                        "[Fix269] #%s 손절 override 가 없어 손실 고정 불가 — "
                        "추가 %s 만큼 손절 금액이 커진다",
                        strategy.id, amount_usdt,
                    )
                elif _new_cap > 0 and _old_cap > 0:
                    _base_loss = _old_cap * Decimal(str(_prev_roi)) / Decimal("100")
                    _new_roi = _base_loss / _new_cap * Decimal("100")
                    strategy.force_sl_roi_override = _new_roi.quantize(Decimal("0.0001"))
                    logger.warning(
                        "[Fix269] #%s %s 손실 고정: 자본 %.2f→%.2f 이므로 "
                        "손절 ROI %.2f%%→%.4f%% (손절 시 손실 %.2f USDT 유지)",
                        strategy.id, strategy.symbol, float(_old_cap), float(_new_cap),
                        float(_prev_roi), float(_new_roi), float(_base_loss),
                    )
            except Exception as _cl_e:
                # 🚨 여기서 실패하면 손실 상한이 깨진 상태다 — 반드시 error 로 남긴다.
                logger.error(
                    "[Fix269] 🚨 #%s 손실 고정 실패 — 추가는 됐고 손절 금액이 커졌다: %s",
                    strategy.id, _cl_e,
                )

        self.db.commit()
        self.db.refresh(order)
        return order

    # ───────── 내부 헬퍼 ─────────
    def _fetch_current_mark_price(self, symbol: str) -> Decimal:
        """거래소에서 현재 mark price 조회 — get_position_risk 의 markPrice 사용 (인증 + 인스턴스용).

        Binance fapi/v1/positionRisk 는 markPrice 를 항상 반환하므로 ticker 별도 호출 불필요.
        포지션이 없어도 markPrice 는 받음.
        """
        try:
            position_risk = self.client.get_position_risk(symbol=symbol)
            if isinstance(position_risk, dict):
                position_risk = [position_risk]
            for item in position_risk:
                if item.get("symbol") == symbol:
                    mark = item.get("markPrice")
                    if mark and Decimal(str(mark)) > 0:
                        return Decimal(str(mark))
            raise ValueError(f"markPrice not found in position_risk response for {symbol}")
        except Exception as e:
            raise ValueError(f"현재가 조회 실패 ({symbol}): {e}") from e

    def _floor_qty_to_step(self, symbol: str, raw_qty: Decimal) -> Decimal:
        """심볼 step_size 로 qty 절사. step_size 못 찾으면 0.001 fallback."""
        from app.models.symbol import Symbol
        from sqlalchemy import select
        sym = self.db.execute(select(Symbol).where(Symbol.symbol == symbol)).scalars().first()
        step = Decimal(str(sym.step_size)) if sym and sym.step_size and Decimal(str(sym.step_size)) > 0 else Decimal("0.001")
        return (raw_qty // step) * step

    def _percent_price_bounds(self, symbol: str, mark_price: Decimal) -> tuple[Decimal, Decimal, Decimal]:
        """심볼 PERCENT_PRICE 필터 → (하한, 상한, tick_size).

        Binance: 주문가 ∈ [mark*multiplierDown, mark*multiplierUp].
        필터/심볼 못 찾으면 보수적 ±5% + tick 0.00000001 fallback.
        """
        from app.models.symbol import Symbol
        from sqlalchemy import select
        sym = self.db.execute(select(Symbol).where(Symbol.symbol == symbol)).scalars().first()
        mult_up = Decimal("1.05")
        mult_down = Decimal("0.95")
        tick = Decimal("0.00000001")
        if sym:
            if sym.tick_size and Decimal(str(sym.tick_size)) > 0:
                tick = Decimal(str(sym.tick_size))
            info = sym.raw_exchange_info or {}
            for f in info.get("filters", []):
                if f.get("filterType") == "PERCENT_PRICE":
                    try:
                        mult_up = Decimal(str(f.get("multiplierUp", mult_up)))
                        mult_down = Decimal(str(f.get("multiplierDown", mult_down)))
                    except Exception:
                        pass
                    break
        lower = mark_price * mult_down
        upper = mark_price * mult_up
        return lower, upper, tick

    def _emergency_close_limit_fallback(
        self, strategy, *, side: str, position_side: str, quantity: Decimal,
        client_order_id: str,
    ) -> dict:
        """-4131 (PERCENT_PRICE) 로 MARKET 거부된 저유동성 심볼의 청산 폴백.

        2026-05-19 사용자 보고 (#62 MLNUSDT): 호가창이 얇아 MARKET 청산이
        PERCENT_PRICE 밴드 밖 → -4131 거부 → 포지션 stuck + 매 cycle 재시도 루프.

        해법: PERCENT_PRICE 밴드 경계가에 reduceOnly 아닌 LIMIT GTC 발송
        (hedge 모드라 positionSide 로 방향 제어 — 기존 MARKET 과 동일 패턴).
        - SELL(롱청산): 하한가 (가장 공격적, 밴드 내 최저) — bid 매칭 즉시 일부 체결
        - BUY(숏청산): 상한가 (가장 공격적, 밴드 내 최고) — ask 매칭
        - 미체결 잔여는 밴드 내 GTC 로 대기 → reconcile/stream 이 추적
        (전량 실패보다 「가능한 만큼 즉시 + 잔여 유효 주문 대기」 가 안전)
        """
        mark = self._fetch_current_mark_price(strategy.symbol)
        lower, upper, tick = self._percent_price_bounds(strategy.symbol, mark)
        if side == "SELL":
            # 하한 이상이어야 수락 → tick ceil 로 하한 바로 위 (가장 공격적)
            limit_price = (lower / tick).to_integral_value(rounding="ROUND_CEILING") * tick
        else:  # BUY
            # 상한 이하여야 수락 → tick floor 로 상한 바로 아래 (가장 공격적)
            limit_price = (upper / tick).to_integral_value(rounding="ROUND_FLOOR") * tick
        if limit_price <= 0:
            raise ValueError(f"PERCENT_PRICE 폴백 가격 계산 실패 (mark={mark}, tick={tick})")
        payload = {
            "symbol": strategy.symbol, "side": side, "positionSide": position_side,
            "type": "LIMIT", "quantity": str(quantity),
            "price": str(limit_price), "timeInForce": "GTC",
            "newClientOrderId": client_order_id,
        }
        logger.warning(
            "emergency_close -4131 fallback: LIMIT GTC strategy=%s symbol=%s side=%s "
            "qty=%s price=%s (mark=%s band=[%s,%s])",
            strategy.id, strategy.symbol, side, quantity, limit_price, mark, lower, upper,
        )
        return self.client.place_order(payload)

    @staticmethod
    def _unrealized_roi_pct(strategy, mark) -> float | None:
        """Fix 363: 인스턴스 ROI% = 가격변동률 × 레버리지 (손절·피라미딩·단계 판정과 같은 자). 결손이면 None."""
        try:
            avg = float(strategy.avg_entry_price or 0)
            m = float(mark or 0)
            lev = float(strategy.leverage or 1) or 1.0
        except Exception:  # noqa: BLE001
            return None
        if avg <= 0 or m <= 0:
            return None
        pct = (m - avg) / avg * 100.0
        if str(strategy.side).upper() == "SHORT":
            pct = -pct
        return pct * lev

    def _trim_before_stage(self, strategy, stage_no: int, *, auto: bool = True) -> None:
        """✂️ Fix 304 — 다음 단계 진입 **전에** 「10 USDT 만 남기고」 정리한다.

        🚨 Fix 305: 자동(`trigger_next_stage`) 과 수동(`enter_stage_at_market`)
           **양쪽**이 이 메서드를 부른다. 한쪽만 걸면 그 경로로 물타기가
           그대로 일어난다 — 이 저장소가 반복해서 당한 함정이다.
        """
        # ═══════════════════════════════════════════════════════════════
        # ⏳ Fix 312 (2026-09-03 사장님): v219 사다리는 **모니터링 후 좋은
        #    포지션에** 다음 단계로 들어간다.
        #
        #    사장님: "부분손절후 10 남기고 다음단계 모니터링 해서
        #             **좋은 포지션에 진입**하는 로직"
        #
        #    🚨 세 방식이 각각 다르다 — 이 대기는 **v219 사다리에만** 붙는다:
        #       · 기본방식  = 정해진 트리거 단가에 **즉시** (사장님 명시)
        #       · OBV 자동  = stage_entry_signal 이 이미 4중 게이트로 판정
        #       · v219 사다리(auto_bb_break_SAJANGNIM_*) = **여기**
        #    대상은 `stage_wait_for_turn_types` 로 가른다 (기본 SAJANGNIM 접두사).
        #
        #    실측: 트리거 도달 후 꺾임을 최대 8~16봉 기다리면
        #          SHORT 32.3% → **47.6% (+15.3%p)**, 과적합 검사 통과.
        #          LONG 은 효과 없음(-1.4%p) → 기본 SHORT 만.
        # ═══════════════════════════════════════════════════════════════
        # 📐 Fix 342 (2026-09-04 사장님 ①): 사다리는 stage_trigger_worker 의 정점-주춤이
        #    이미 「최고점 찍고 꺾임」을 판정했다. 여기서 Fix 312 꺾임 대기를 또 걸면
        #    같은 사상을 두 구현이 이중으로 막는다(정점-주춤 OK → Fix 312 대기 → 미진입).
        #    ladder_peak_stall_enabled 가 켜진 동안은 대기를 생략한다.
        _ladder_ps = False
        try:
            if (str(getattr(strategy, "capital_management_mode", "") or "").lower()
                    == "stage_ladder"):
                from app.services.system_settings_service import SystemSettingsService as _SS342
                _ladder_ps = _SS342(self.db).get_bool("ladder_peak_stall_enabled", True)
        except Exception:
            _ladder_ps = False
        try:
            from app.services.stage_entry_timing import should_enter_now as _wait_ok
            _stype = None
            try:
                from app.models.strategy_template import StrategyTemplate as _STpl2
                _t2 = (self.db.get(_STpl2, strategy.strategy_template_id)
                       if strategy.strategy_template_id else None)
                _stype = _t2.strategy_type if _t2 else None
            except Exception:
                _stype = None
            if _ladder_ps:
                _good, _good_why = True, "정점-주춤(Fix 342)이 이미 판정 — Fix 312 대기 생략"
            else:
                _good, _good_why = _wait_ok(
                    self.db, self.client, strategy.symbol, strategy.side, _stype,
                )
        except Exception as _we:
            logger.warning("[Fix312] 대기 판정 오류 → 진입 허용: %s", _we)
            _good, _good_why = True, "판정 오류 (fail-open)"
        if not _good:
            logger.info(
                "[Fix312] %s #%s 단계%s — %s",
                strategy.symbol, strategy.id, stage_no, _good_why,
            )
            raise ValueError(f"[Fix312] {strategy.symbol} 단계 {stage_no}: {_good_why}")

        from app.services.stage_trim import (
            ACTION_BLOCK, ACTION_SKIP,
            compute_trim, cumulative_loss_exceeded, trim_enabled,
        )
        if trim_enabled(self.db, strategy) and stage_no > 1:   # Fix 313
            # 🚨 Fix 306 (사장님 「손실 그래도 계산되어야 하는거 아닌가?」)
            #   단계마다 청산하면 평단이 리셋돼 강제 손절 ROI 도 0 부터 다시
            #   시작한다 = 누적 손실이 아무리 커도 손절에 안 잡힌다.
            #   사장님 사다리의 「3번 지면 멈춘다」를 **금액으로도** 보장한다.
            #   (설정 미입력이면 무제한 = 기본 동작 불변)
            _over, _cum_why = cumulative_loss_exceeded(self.db, strategy)
            if _over:
                logger.warning(
                    "[Fix306] %s #%s 단계%s 진입 중단 — %s",
                    strategy.symbol, strategy.id, stage_no, _cum_why,
                )
                raise ValueError(
                    f"[Fix306] {strategy.symbol} 단계 {stage_no} 진입 중단: {_cum_why}"
                )
            _cur_qty = self._fetch_current_position_qty(strategy)
            # 🚨 Fix 316: 조회 실패(None)를 falsy 로 흘려보내면 **trim 을 건너뛰고
            #    진입 주문이 그대로 나간다** = 물타기로 조용히 되돌아간다.
            #    바로 위 주석이 "fail-CLOSED 로 둔다" 라고 선언했는데 코드가 반대였다.
            if _cur_qty is None:
                logger.warning(
                    "[Fix316] %s #%s 단계%s 진입 중단 — 포지션 조회 실패 "
                    "(정리 여부를 판정할 수 없다)",
                    strategy.symbol, strategy.id, stage_no,
                )
                raise ValueError(
                    f"[Fix316] {strategy.symbol} 단계 {stage_no}: 포지션 조회 실패로 중단"
                )
            if _cur_qty > 0:
                # 🚨 Fix 305: `_fetch_current_mark_price` 는 실패 시 **예외를 던진다.**
                #   감싸지 않으면 시세 조회 실패가 곧바로 단계 진입 실패 알림이 된다
                #   (15초 주기 워커라 하루 5,760건).
                try:
                    _mark = self._fetch_current_mark_price(strategy.symbol)
                except Exception as _me:
                    _mark = None
                    logger.warning("[Fix304] %s 현재가 조회 실패: %s", strategy.symbol, _me)
                # 🎯 Fix 363 (2026-09-09 사장님): 「10 USDT 만 남기고 정리」는 **손실일 때** 이야기다. 이익 중인 포지션을
                #   잘라내고 300 을 넣던 것을 막는다 (이익 중이면 정리 없이 그대로 다음 단계).
                _roi363 = self._unrealized_roi_pct(strategy, _mark)
                if _roi363 is not None and _roi363 > 0:
                    if auto:
                        # Fix 363b: 자동 단계 진입은 손실에서만 — 이익 중이면 정리도 진입도 하지 않는다 (워커의 대기 게이트와 이중 방어)
                        raise ValueError(
                            f"[Fix363] {strategy.symbol} 단계 {stage_no}: 이익 중(ROI {_roi363:+.2f}%) — 자동 단계 진입 중단"
                        )
                    logger.info(
                        "[Fix363] %s #%s 단계%s 이익 중(ROI %+.2f%%) → (수동) 정리 없이 진입",
                        strategy.symbol, strategy.id, stage_no, _roi363,
                    )
                    return
                _close_qty, _keep_qty, _why, _act = compute_trim(
                    self.db, strategy.symbol, _cur_qty, _mark,
                    leverage=strategy.leverage,      # Fix 324: 「10 usdt」는 증거금
                )
                if _act == ACTION_SKIP:
                    # 🌟 Fix 316: 「정리 불필요」는 **중단이 아니다.**
                    #   사장님 사다리 1단계(10 USDT x 레버2 = 명목 20)가 여기다 —
                    #   "첫진입이 10이라 손절없이 그냥 좋은 포지션에 2단계 300으로 진입".
                    logger.info(
                        "[Fix316] %s #%s 단계%s 정리 없이 진입 — %s",
                        strategy.symbol, strategy.id, stage_no, _why,
                    )
                elif _act == ACTION_BLOCK:
                    # 판정 자체가 불가(필터·가격 결손) → 물타기를 막기 위해 중단
                    logger.warning(
                        "[Fix304] %s #%s 단계%s 진입 **중단** — 정리 불가: %s",
                        strategy.symbol, strategy.id, stage_no, _why,
                    )
                    raise ValueError(
                        f"[Fix304] {strategy.symbol} 단계 {stage_no} 진입 전 "
                        f"「10 USDT 남기고 청산」을 판정할 수 없어 중단합니다: {_why}"
                    )
                elif _close_qty > 0:
                    logger.warning(
                        "[Fix304] %s #%s 단계%s 진입 전 정리: %s",
                        strategy.symbol, strategy.id, stage_no, _why,
                    )
                    # 부분 청산이면 status 가 유지되고 미체결도 살아 있다
                    # (execution_service 2026-06-08 fix). 전략이 죽지 않는다.
                    self.emergency_close_position(
                        strategy.id, quantity=_close_qty,
                        for_stage_transition=True,      # Fix 305
                    )
                    self.db.refresh(strategy)
                    # 🔁 Fix 364c (C1): 진입 전 정리도 「부분손절 = 새 사이클」이다 — 여기서 리셋하지 않으면 새 단계가 추가(피라미딩)를 못 받는다
                    try:
                        from app.workers.success_pyramiding_worker import reset_pyramid_count
                        if reset_pyramid_count(strategy.id):
                            logger.info("[Fix338] #%s 피라미딩 카운터 리셋 (진입 전 정리 = 새 사이클)", strategy.id)
                    except Exception as _e364:
                        logger.debug("[Fix338] 카운터 리셋 실패 (무시): %s", _e364)


    def _assert_symbol_allowed(self, strategy) -> None:
        """🚫 Fix 303 (2026-09-03 사장님 「이것들은 포지션에서 제외해줘」).

        BTCUSDT/ETHUSDT 계열은 거래소 MIN_NOTIONAL 이 20~50 이라 사장님 사양
        (「모든 단계에서 10 USDT 만 남기고 청산하고 다음 단계 진입」)의 잔량을
        남길 수 없다. 남기면 reduceOnly 가 거부되어 **팔 수 없는 dust** 가 된다.
        (이 저장소는 dust orphan 하나로 계정 전체가 막힌 전력이 있다.)

        🚨 **진입 주문을 만드는 함수 전부**가 이걸 부른다:
             `_place_stage_entry_order` / `_place_market_entry` / `_place_limit_entry`
           후보 생산자(워커)마다 거는 방식은 이 저장소에서 반복해서 실패했다 —
           「게이트는 있는데 한 경로가 그 함수를 안 부른다」. 주문 직전에 두면
           어떤 워커가 만들어도, 시장가든 지정가든 새어나갈 수 없다.
           `tests/test_symbol_exclusion.py` 가 세 곳 모두를 정적으로 고정한다.

        ⚠️ **신규 진입만** 막는다. 이미 열린 포지션은 건드리지 않는다 —
           자금 조작은 사장님 판단이다. (지시 시점 해당 종목 보유 0건 확인)
        """
        from app.services.symbol_exclusion import SETTING_KEY, is_excluded
        if is_excluded(self.db, strategy.symbol):
            raise ValueError(
                f"[Fix303] {strategy.symbol} 는 자동매매 제외 심볼입니다 "
                f"(MIN_NOTIONAL 이 커서 「10 USDT 잔량」 규칙을 만족할 수 없음). "
                f"해제하려면 SystemSetting '{SETTING_KEY}' 를 조정하십시오."
            )

    def _place_market_entry(self, strategy, *, stage_no: int | None, qty: Decimal, current_price: Decimal, suffix: str) -> Order:
        """공통 MARKET 진입 주문 (stage 또는 ad-hoc).

        2026-05-21 Phase 2B (사장님 요구): 진입 직후 1초 검증 — qty 가 의도대로 증가했나.
        자동 재시도는 안 함 (중복 진입 risk) — 알림만으로 사장님 인지.
        """
        self._assert_symbol_allowed(strategy)   # 🚫 Fix 303

        # 검증 기준 — 발송 전 거래소 실 포지션 (DB current_position_qty 가 stale 일 수 있음).
        initial_qty = self._fetch_current_position_qty(strategy)

        side = "BUY" if strategy.side == "LONG" else "SELL"
        position_side = strategy.side
        client_order_id = self._new_client_order_id(strategy.symbol, suffix)
        payload = {
            "symbol": strategy.symbol,
            "side": side,
            "positionSide": position_side,
            "type": "MARKET",
            "quantity": str(qty),
            "newClientOrderId": client_order_id,
        }
        adapter = self.execution_router.route_for_type(payload["type"])
        response = adapter.place_order(payload)
        order = Order(
            strategy_instance_id=strategy.id,
            stage_no=stage_no,
            purpose="ENTRY",
            symbol=strategy.symbol,
            side=side,
            position_side=position_side,
            order_type="MARKET",
            time_in_force=None,
            client_order_id=client_order_id,
            exchange_order_id=response.get("orderId"),
            trigger_price=None,
            price=current_price,  # 참고용 (체결가는 avg_price 가 정확)
            orig_qty=qty,
            executed_qty=Decimal(str(response.get("executedQty", "0"))),
            avg_price=Decimal(str(response.get("avgPrice"))) if response.get("avgPrice") else None,
            status=response.get("status", "NEW"),
            raw_request=payload,
            raw_response=response,
        )
        self.order_repo.create(order)
        self.db.commit()

        # ENTRY 검증 — initial_qty 조회 실패 시 (네트워크 등) skip.
        if initial_qty is not None:
            self._verify_entry_applied(
                strategy,
                initial_qty=initial_qty,
                expected_increase=qty,
                stage_no=stage_no,
            )

        return order

    # 진입 검증 — 1초 (MARKET 즉시 체결 — 청산 3초보다 짧게).
    # 자동 재시도 안 함 — 중복 진입 위험 (사장님 자본이 두 번 들어갈 수 있음).
    ENTRY_VERIFY_DELAY_SECONDS = 1.0

    # Phase 3 (2026-05-21 사장님 요구): ENTRY MARKET 사전 검증 안전 마진 (수수료/슬리피지 대비).
    # 0.05 = 5% 버퍼. 필요 마진 × 1.05 < 가용 잔액 이어야 통과.
    # 너무 작으면 거래소가 -2027 거절, 너무 크면 정상 진입 차단.
    PREFLIGHT_MARGIN_BUFFER_RATIO = Decimal("1.05")

    def _preflight_entry_market_check(
        self,
        strategy,
        *,
        qty: Decimal,
        current_price: Decimal,
        purpose: str,
    ) -> None:
        """ENTRY MARKET 발송 전 가용 USDT 마진 사전 검증 (Phase 3).

        실패 시 `PreflightCheckFailed` 예외 발생 — caller (API endpoint) 가 400 으로 변환.
        API 호출 자체 실패 (네트워크 등) 는 skip — 거래소가 직접 거절하면 -2027 받음.

        의도:
          - 거래소 -2027 (Margin is insufficient) 거절을 사전 차단
          - 사장님이 「💉 포지션 추가」 / 「▶ 다음 단계」 클릭 시 즉시 에러 안내
            (거래소 응답까지 1~2초 기다리지 않아도 됨)
          - 사장님 친절 에러 메시지 — 필요 / 가용 USDT 명시
        """
        notional = qty * current_price
        leverage = Decimal(str(strategy.leverage or 1))
        if leverage <= 0:
            leverage = Decimal("1")
        required_margin = (notional / leverage) * self.PREFLIGHT_MARGIN_BUFFER_RATIO

        try:
            balances = self.client.get_balance()
        except Exception as e:
            # 사전 체크 자체 실패 — 거래소가 직접 거절하면 -2027 받음. skip 으로 진행.
            logger.warning(
                "Preflight margin check API 실패 (skip, 거래소가 직접 거절 시 -2027): %s", e,
            )
            return

        usdt_available = Decimal("0")
        for b in balances or []:
            if b.get("asset") == "USDT":
                # availableBalance = 신규 포지션 가능한 가용 잔액 (다른 포지션 마진 제외).
                try:
                    usdt_available = Decimal(str(b.get("availableBalance", "0")))
                except (InvalidOperation, TypeError):
                    usdt_available = Decimal("0")
                break

        if usdt_available >= required_margin:
            return  # 정상 — 진입 진행

        # 마진 부족 — 사전 차단
        logger.warning(
            "Preflight 마진 부족 차단: strategy=%s purpose=%s qty=%s price=%s "
            "required=%s (×1.05) available=%s",
            strategy.id, purpose, qty, current_price, required_margin, usdt_available,
        )
        # RiskEvent 기록 — 운영 추적
        self.db.add(RiskEvent(
            strategy_instance_id=strategy.id,
            event_type="PREFLIGHT_BLOCKED",
            severity="WARN",
            title=f"⛔ 사전 검증 차단 — #{strategy.id} {strategy.symbol} {strategy.side} ({purpose})",
            message=(
                f"가용 마진 부족으로 진입 사전 차단됨 (거래소 호출 X).\n"
                f"  요청 수량: {qty}\n"
                f"  요청 가격: {current_price}\n"
                f"  필요 마진 (×1.05 버퍼): {required_margin:.4f} USDT\n"
                f"  가용 잔액: {usdt_available:.4f} USDT\n"
                f"\n"
                f"조치: Binance 계정에 USDT 입금 또는 다른 포지션 청산 후 재시도."
            ),
            event_payload={
                "strategy_id": strategy.id,
                "purpose": purpose,
                "qty": str(qty),
                "current_price": str(current_price),
                "required_margin": str(required_margin),
                "usdt_available": str(usdt_available),
            },
        ))
        self.db.commit()
        raise PreflightCheckFailed(
            f"가용 USDT 마진 부족 — 필요 ≈ {required_margin:.2f} USDT (수수료/슬리피지 5% 버퍼 포함), "
            f"가용 {usdt_available:.2f} USDT. "
            f"Binance 계정에 USDT 입금하거나 다른 포지션을 정리한 후 재시도하세요."
        )

    def _verify_entry_applied(
        self,
        strategy,
        *,
        initial_qty: Decimal,
        expected_increase: Decimal,
        stage_no: int | None,
    ) -> None:
        """MARKET 진입 직후 거래소 포지션 증가 검증 (Phase 2B, 사장님 요구).

        성공: qty 가 expected_increase 의 90% 이상 증가 → log only, 정상 진행
        실패: RiskEvent + 텔레그램 알림 (자동 재시도 X — 중복 진입 risk)

        자동 재시도 안 하는 이유:
          - 거래소 응답이 늦게 와서 실제로는 체결됐는데 검증 시점에 0 으로 보일 수도
          - 재시도하면 자본이 두 번 들어가는 위험 (실측 사례 못 잡으면 큰 손실)
          - 사장님이 알림 받고 거래소 확인 후 수동 처리 권장

        검증 호출 자체 실패 시 status 변경 안 함 — 보수적 skip (reconcile 백업).
        """
        time.sleep(self.ENTRY_VERIFY_DELAY_SECONDS)
        post_qty = self._fetch_current_position_qty(strategy)
        if post_qty is None:
            # 검증 호출 실패 — 보수적 skip. reconcile 이 다음 cycle 에 sync.
            return

        actual_increase = post_qty - initial_qty
        success_threshold = expected_increase * EMERGENCY_CLOSE_SUCCESS_THRESHOLD_RATIO
        if actual_increase >= success_threshold:
            logger.info(
                "ENTRY 검증 성공: strategy=%s stage=%s initial=%s post=%s increased=%s",
                strategy.id, stage_no, initial_qty, post_qty, actual_increase,
            )
            return

        # 검증 실패 — 알림만 (자동 재시도 X)
        logger.warning(
            "ENTRY 검증 실패 (자동 재시도 안 함 — 중복 진입 risk): "
            "strategy=%s stage=%s initial=%s post=%s increased=%s expected=%s",
            strategy.id, stage_no, initial_qty, post_qty, actual_increase, expected_increase,
        )
        title = f"⚠️ 진입 검증 실패 — #{strategy.id} {strategy.symbol} {strategy.side}"
        body = (
            f"MARKET 진입 주문 발송 후 {self.ENTRY_VERIFY_DELAY_SECONDS:.0f}초 검증 실패.\n"
            f"  stage: {stage_no or 'ad-hoc'}\n"
            f"  발송 전 거래소 qty: {initial_qty}\n"
            f"  요청 진입 qty: +{expected_increase}\n"
            f"  발송 후 거래소 qty: {post_qty} (증가량 {actual_increase})\n\n"
            f"거래소가 주문을 접수했으나 포지션이 의도대로 증가하지 않음. "
            f"체결 지연 / 부분 체결 / 거래소 거절 의심.\n\n"
            f"⚠️ 자동 재시도 안 함 — 중복 진입 시 자본이 두 번 들어갈 위험.\n\n"
            f"조치:\n"
            f"  1) Binance 거래소 UI 에서 실 포지션 상태 확인\n"
            f"  2) 체결 안 됐으면 「▶ 다음 단계」 또는 「💉 포지션 추가」 로 수동 재시도\n"
            f"  3) reconcile 이 1~2분 안에 자동 sync 시도"
        )
        self.db.add(RiskEvent(
            strategy_instance_id=strategy.id,
            event_type="ENTRY_VERIFY_FAILED",
            severity="WARN",
            title=title,
            message=body,
            event_payload={
                "strategy_id": strategy.id,
                "stage_no": stage_no,
                "initial_qty": str(initial_qty),
                "expected_increase": str(expected_increase),
                "post_qty": str(post_qty),
                "actual_increase": str(actual_increase),
            },
        ))
        try:
            from app.services.notification_service import NotificationService
            NotificationService(self.db).send_system_alert(title=title, body=body)
        except Exception as e:
            logger.warning("ENTRY 검증 실패 알림 실패: %s", e)
        self.db.commit()

    def _place_limit_entry(self, strategy, *, stage_no: int | None, qty: Decimal, limit_price: Decimal, suffix: str) -> Order:
        """공통 LIMIT 진입 주문 (ad-hoc 지정가 진입용)."""
        self._assert_symbol_allowed(strategy)   # 🚫 Fix 303
        side = "BUY" if strategy.side == "LONG" else "SELL"
        position_side = strategy.side
        client_order_id = self._new_client_order_id(strategy.symbol, suffix)
        payload = {
            "symbol": strategy.symbol,
            "side": side,
            "positionSide": position_side,
            "type": "LIMIT",
            "quantity": str(qty),
            "price": str(limit_price),
            "timeInForce": "GTC",
            "newClientOrderId": client_order_id,
        }
        adapter = self.execution_router.route_for_type(payload["type"])
        response = adapter.place_order(payload)
        order = Order(
            strategy_instance_id=strategy.id,
            stage_no=stage_no,
            purpose="ENTRY",
            symbol=strategy.symbol,
            side=side,
            position_side=position_side,
            order_type="LIMIT",
            time_in_force="GTC",
            client_order_id=client_order_id,
            exchange_order_id=response.get("orderId"),
            trigger_price=limit_price,
            price=limit_price,
            orig_qty=qty,
            executed_qty=Decimal(str(response.get("executedQty", "0"))),
            avg_price=Decimal(str(response.get("avgPrice"))) if response.get("avgPrice") else None,
            status=response.get("status", "NEW"),
            raw_request=payload,
            raw_response=response,
        )
        self.order_repo.create(order)
        return order

    # 🛡 2026-06-07 사장님 메인넷 재발 사례 후 강화 (Binance API -1100 = invalid character):
    # Binance Futures legal range = ^[A-Z:/a-z0-9_-]{1,36}$ (대소문자 + 콜론/슬래시/언더바/하이픈, 1~36자)
    # 우리 코드 = 안전 포맷이지만 = 만일에 invalid character 통과 시 = 사전 차단.
    # = silent bug 사전 방지 (Binance 거절 전 = ValueError 즉시 raise + Sentry capture)
    _BINANCE_CID_PATTERN = re.compile(r'^[A-Za-z0-9_]{1,36}$')

    @staticmethod
    def _new_client_order_id(symbol: str, suffix: str) -> str:
        """Binance newClientOrderId — 절대 안전 포맷 (사용자 #26 JELLYJELLYUSDT 3차 fix).

        2026-05-12 v1 (35자) → 2026-05-13 v2 (32자, 하이픈) → 32자도 -4015 reject 됨.
        2026-05-13 v3: 하이픈 → 언더스코어 + 28자 cap.
        2026-06-07 v4: 사장님 메인넷 재발 -1100 사례 후 사전 검증 추가.

        근거 — Binance Futures 공식 spec:
            newClientOrderId: STRING ^[a-zA-Z0-9_]*$ length<36
        Spot 은 하이픈/콜론 허용하지만 Futures 는 [a-zA-Z0-9_] 만 명시 ← 하이픈 거부 가능성.
        실제로 32자 (하이픈 포함) reject 됨 → 하이픈이 문제 가능 → underscore 로 교체.

        v3 포맷: `{symbol}_{suffix}_{uuid_hex[:N]}` (하이픈 X, alphanumeric+underscore 만)
        - JELLYJELLYUSDT(14) + EXIT(4) → base 20, uuid 8 → 28자 ✓
        - SAGAUSDT(8) + ENTRY10M(8) → base 18, uuid 10 → 28자 ✓
        - BTCUSDT(7) + EXIT(4) → base 13, uuid 15 → 28자 ✓
        모든 케이스 ≤28자 + alphanumeric/underscore 만 → Binance Futures 절대 안전.

        v4 (2026-06-07) 추가:
        - Input sanitize: symbol/suffix 안 invalid character 사전 제거
        - Pattern 사전 검증: 반환 전 = regex 확인 → 미일치 시 ValueError + logger.error
        - 사장님 자본 보호 = Binance 거절 전 = silent bug 즉시 catch
        """
        import re as _re_local
        MAX_LEN = 28              # v3: Binance Futures 매우 보수적 cap (실 한도 < 32 추정)
        PREFERRED_UUID = 16       # 충분한 충돌 방지 (64 bits)
        # MIN_UUID = 4 (=16^4 = 65536 unique). 실 운영은 sub-minute 단위 발사라 충분.
        # 더 큰 prefix (긴 symbol+suffix) 는 prefix 보존 우선 — uuid 줄여서 MAX_LEN 보장.
        MIN_UUID = 4

        # 🛡 v4 input sanitize — symbol/suffix 안 invalid character 사전 제거
        # (사장님 메인넷 -1100 재발 사례: symbol/suffix 출처 외부일 수도 + 방어적)
        safe_symbol = _re_local.sub(r'[^A-Za-z0-9_]', '', str(symbol or ''))
        safe_suffix = _re_local.sub(r'[^A-Za-z0-9_]', '', str(suffix or ''))
        if not safe_symbol:
            safe_symbol = "UNKNOWN"  # symbol 없으면 safe default
        if not safe_suffix:
            safe_suffix = "X"  # suffix 없으면 1자 default

        base_len = len(safe_symbol) + 1 + len(safe_suffix) + 1  # symbol + "_" + suffix + "_"
        uuid_len = max(MIN_UUID, min(PREFERRED_UUID, MAX_LEN - base_len))
        cid = f"{safe_symbol}_{safe_suffix}_{uuid4().hex[:uuid_len]}"  # ← 하이픈 → 언더스코어
        final = cid[:MAX_LEN]      # 안전장치 — 어떤 입력에도 28자 보장

        # 🛡 v4 사전 검증 — Binance Futures pattern 일치 확인
        if not ExecutionService._BINANCE_CID_PATTERN.match(final):
            # Binance 거절 전 즉시 알림 (silent bug 차단)
            logger.error(
                "[cid-invalid] _new_client_order_id 생성 결과 = Binance 패턴 미일치! "
                "cid=%s symbol=%s safe_symbol=%s suffix=%s safe_suffix=%s "
                "(이 메시지 = Sentry 자동 capture + 사장님 즉시 인지 필요)",
                final, symbol, safe_symbol, suffix, safe_suffix,
            )
            raise ValueError(
                f"⚠️ client_order_id 생성 실패 (Binance 패턴 위반): "
                f"cid='{final}' from symbol='{symbol}' suffix='{suffix}'. "
                f"필수: ^[A-Za-z0-9_]{{1,36}}$"
            )
        return final
