import logging
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from sqlalchemy import select
from app.integrations.binance.mapper import map_order_update_event, map_account_update_event
from app.models.order import Order
from app.models.position import Position
from app.models.risk_event import RiskEvent
from app.models.strategy_instance import StrategyInstance
from app.models.strategy_stage_plan import StrategyStagePlan
from app.observability.metrics import user_stream_events_total
from app.services.mark_price_cache import get_mark_price

logger = logging.getLogger(__name__)


def _trigger_realtime_reentry_async() -> None:
    """🎯 사장님 사상 (2026-08-21): 청산 즉시 = 재진입 판단!

    stream_service의 청산 처리 → 비동기 thread → realtime_reentry!
    = 초 단위 반응! (매 1분 워커 = fallback!)
    """
    try:
        from app.workers.realtime_reentry_worker import run_realtime_reentry
        result = run_realtime_reentry()
        if result.get("entered_fail_reentry", 0) + result.get("entered_success_reentry", 0) > 0:
            logger.info("[stream→RT_REENTRY] 진입: %s", result)
    except Exception as e:
        logger.warning("[stream→RT_REENTRY] 실패 (fail-open): %s", e)


class StreamService:
    def __init__(self, db, *, account_id: int | None = None, is_primary: bool = True) -> None:
        self.db = db
        # 서브계정 스트림(is_primary False)은 주 계정 공용 상태(마틴게일 재진입 카운터·실시간 재진입 트리거)를 건드리지 않는다.
        self.is_primary = bool(is_primary)
        # 🔐 다계정 3a (2026-12-09): 이 스트림이 어느 계정 것인지. None = 옛 동작(계정 조건 없음).
        #   계정별 스트림에서는 다른 계정 전략에 체결·포지션을 붙이지 않는다.
        self.account_id = account_id

    def _other_account(self, strategy) -> bool:
        return (self.account_id is not None and strategy is not None
                and getattr(strategy, "exchange_account_id", None) != self.account_id)

    def handle_order_trade_update(self, payload: dict) -> None:
        user_stream_events_total.labels(event_type="ORDER_TRADE_UPDATE").inc()
        mapped = map_order_update_event(payload)
        order = self.db.execute(select(Order).where(Order.client_order_id == mapped["client_order_id"])).scalar_one_or_none()
        if not order and str(mapped["client_order_id"] or "").startswith("bnd"):
            return      # 🧺 Fix 603 분산 묶음 주문 — 결과는 묶음 워커가 직접 조회한다
        if not order:
            self.db.add(RiskEvent(strategy_instance_id=None, event_type="ORDER_TRADE_UPDATE", severity="WARN", title="📡 매칭 안 된 거래소 이벤트", message="시스템에 등록되지 않은 주문 (수동 거래 또는 외부 발생)에 대한 stream 이벤트 — 거래 로직 영향 없음", event_payload=payload))
            self.db.commit()
            return
        # ===== Idempotency / delta-based ledger update =====
        # Bug history:
        #   2026-05-02 (#79 LABUSDT -665 사례) — 같은 FILLED 이벤트 중복 → realized_pnl 이중 누적.
        #     Fix: prev_status == "FILLED" 면 skip.
        #   2026-05-04 (#92 BABYUSDT -286 차이 = TP3 close qty 정확 일치) — PARTIALLY_FILLED →
        #     FILLED 흐름에서 같은 trade settlement 의 신규 체결분이 두 번 차감.
        #     prev_status == "FILLED" 만 검사하던 idempotent gate 통과 후 두 번째 처리.
        #     Fix: delta_executed (= new - prev) 만큼만 처리. 누적 executed_qty 가 아닌 delta 사용.
        #     이렇게 하면 같은 trade 가 여러 번 와도 두 번째 호출 delta=0 → skip. PARTIAL→FILLED
        #     흐름에서도 PARTIAL 시 차감한 만큼은 prev_executed_qty 에 기록되어 FILLED 차감 시
        #     중복되지 않음.
        if self.account_id is not None and order.strategy_instance_id is not None:
            _owner = self.db.get(StrategyInstance, order.strategy_instance_id)
            if self._other_account(_owner):
                logger.warning("[3a] 계정 #%s 스트림에 다른 계정 전략 #%s 의 주문 이벤트 — 무시", self.account_id, order.strategy_instance_id)
                return
        prev_status = order.status
        prev_executed_qty = Decimal(str(order.executed_qty or 0))
        new_executed_qty = Decimal(str(mapped["executed_qty"] or "0"))
        delta_executed = new_executed_qty - prev_executed_qty

        order.exchange_order_id = mapped["exchange_order_id"]
        order.status = mapped["status"]
        order.executed_qty = new_executed_qty
        order.avg_price = Decimal(str(mapped["avg_price"])) if mapped["avg_price"] else order.avg_price

        # Idempotent gate (delta 기반):
        # delta <= 0 → 신규 체결량 없음 = 이전과 동일한 settlement 의 중복 이벤트 → ledger update skip.
        # 단, status 자체는 위에서 이미 갱신됨 (PARTIAL → FILLED 같은 의미있는 status 전이 보존).
        if delta_executed <= 0:
            self.db.commit()
            return

        strategy = self.db.get(StrategyInstance, order.strategy_instance_id)

        # 🚨 Fix 396 (2026-09-23): 「💉 포지션 추가」의 **LIMIT** 은 체결된 만큼만 자본에 넣는다.
        #
        #   MARKET 추가는 주문 직후 `execution_service`(Fix 157)가 올린다. LIMIT 은 미체결·취소가
        #   가능하므로 그때 올리면 과대 기록이다 (사장님 #4564: 0.01577 지정가 추가가 체결 0 인데
        #   total_capital 은 +100 되어 있었다).
        #   단계 진입(stage_no 있음)은 계획 자본이 이미 반영돼 있으므로 건드리지 않는다.
        if (
            strategy is not None
            and order.purpose == "ENTRY"
            and order.stage_no is None
            and (order.order_type or "").upper() == "LIMIT"
        ):
            try:
                _px = Decimal(str(order.avg_price or order.price or 0))
                _lev = Decimal(str(strategy.leverage or 1)) or Decimal("1")
                _added = (delta_executed * _px) / _lev      # 명목 ÷ 레버리지 = 사장님 자본(margin)
                if _added > 0:
                    _prev = Decimal(str(strategy.total_capital or 0))
                    strategy.total_capital = _prev + _added
                    logger.info(
                        "[Fix396] #%s %s LIMIT 추가 체결분 반영: total_capital %.2f → %.2f "
                        "(+%.2f = 체결 %s × %s ÷ %s)",
                        strategy.id, strategy.symbol, float(_prev), float(strategy.total_capital),
                        float(_added), delta_executed, _px, _lev,
                    )
            except Exception as _ce:      # 진단·기록 실패가 체결 처리를 막으면 안 된다
                logger.warning("[Fix396] #%s LIMIT 추가 자본 반영 실패 (체결 처리는 계속): %s",
                               order.strategy_instance_id, _ce)

        if strategy and order.purpose == "ENTRY" and order.status == "FILLED":
            # 2026-05-04 fix: 옵션 C 1~10단계 동적 지원. 이전엔 1~4단계 dict lookup 이라
            # 5+ 단계 진입 시 status 가 STAGE4_OPEN 에 stuck → UI 잘못 + reconcile 자가
            # 회복도 STAGE5+ 미지원이라 stuck 가중. f-string 으로 N단계 모두 처리.
            if order.stage_no and 1 <= order.stage_no <= 10:
                strategy.status = f"STAGE{order.stage_no}_OPEN"
            # 🚨 2026-07-24 v127 HIGH fix: ENTRY FILLED 시 qty 즉시 sync!
            #   옛 silent bug: ACCOUNT_UPDATE 유실 시 qty stale (30초~2분) → TP1 계획보다 작은 청산량!
            #   fix: EXIT partial (line 182) 패턴 재사용 = _fetch_actual_position_qty 호출!
            try:
                actual_qty = self._fetch_actual_position_qty(strategy)
                if actual_qty is not None:
                    strategy.current_position_qty = actual_qty
            except Exception as _e:
                logger.warning(
                    "[stream v127] ENTRY FILLED qty sync 실패 (계속!): strategy=%s error=%s",
                    strategy.id, _e,
                )
            # 단계별 계획 row 갱신 + 첫 진입 시점 추적 (알림 중복 방지).
            # Bug fix (2026-04-30): race condition 해결을 위해 atomic UPDATE WHERE 로 변경.
            # 이전엔 SELECT 후 in-memory mark + commit 이라 동시 처리되는 두 ORDER_TRADE_UPDATE
            # 가 둘 다 is_triggered=False 로 읽고 둘 다 알림 발송하는 문제. atomic 으로 바꾸면
            # rowcount=1 이 첫 FILLED 인식 1 회에만 나옴.
            from sqlalchemy import update as sa_update
            update_result = self.db.execute(
                sa_update(StrategyStagePlan)
                .where(StrategyStagePlan.strategy_instance_id == strategy.id)
                .where(StrategyStagePlan.stage_no == order.stage_no)
                .where(StrategyStagePlan.is_triggered.is_(False))
                .values(is_triggered=True, triggered_at=datetime.now(timezone.utc))
            )
            just_triggered_now = update_result.rowcount > 0
            # 알림 본문에 쓸 stage_plan 데이터 (planned_capital 등) 는 다시 SELECT
            stage_plan = self.db.execute(
                select(StrategyStagePlan)
                .where(StrategyStagePlan.strategy_instance_id == strategy.id)
                .where(StrategyStagePlan.stage_no == order.stage_no)
                .limit(1)
            ).scalars().first()
            # Telegram 알림은 첫 FILLED 인식 시 1회만 발송 (atomic gate)
            if just_triggered_now:
                try:
                    from app.services.notification_service import NotificationService
                    NotificationService(self.db).send_stage_entered_alert(
                        strategy_instance_id=strategy.id,
                        symbol=strategy.symbol,
                        side=strategy.side,
                        stage_no=order.stage_no,
                        entry_price=order.avg_price or order.price,
                        qty=order.executed_qty,
                        invested_capital=stage_plan.planned_capital if stage_plan else None,
                        avg_entry_price=strategy.avg_entry_price,
                    )
                except Exception as _e:  # 알림 실패해도 거래 로직은 영향 없음
                    logger.warning("[#13] stage_entered_alert 발송 실패 strategy=%s stage=%s: %s", strategy.id, order.stage_no, _e)
            # 2026-06-02 (#11): ENTRY 의 commission 도 차감 (realized_pnl 정확성).
            # ENTRY 는 PnL 0 이지만 commission 은 발생 → strategy.realized_pnl 에서 차감.
            try:
                commission_str = mapped.get("commission") or "0"
                commission_asset = (mapped.get("commission_asset") or "").upper()
                if commission_asset == "USDT":
                    entry_commission = Decimal(str(commission_str))
                    if entry_commission > 0:
                        prev_realized = Decimal(str(strategy.realized_pnl or 0))
                        strategy.realized_pnl = (prev_realized - entry_commission).quantize(Decimal("0.01"))
            except Exception as _e:
                logger.warning("[#13] ENTRY commission 차감 실패 strategy=%s: %s", strategy.id if strategy else None, _e)
        elif strategy and order.purpose == "EXIT" and order.status in ("FILLED", "PARTIALLY_FILLED"):
            # 부분 청산 (TP1/2/3) vs 전체 청산 구분.
            # Bug fix history:
            #   2026-04-30 PM (#58 NAORISUSDT) — TP1 부분 청산이 전체 청산처럼 처리되어 잔량 누락.
            #     Fix: cur_qty - exec_qty 로 remaining 계산해서 partial vs full 구분.
            #   2026-05-04 (#92 BABYUSDT -286) — PARTIAL → FILLED 흐름에서 같은 trade 의
            #     신규 qty 가 두 번 차감 (TP3 close 286 이 두 번 → DB -574, 거래소 -860).
            #     Fix: 누적 executed_qty 가 아닌 delta_executed 만큼만 차감.
            cur_qty_abs = Decimal(str(strategy.current_position_qty or 0)).copy_abs()
            delta_abs = delta_executed.copy_abs()
            remaining_abs = cur_qty_abs - delta_abs
            # is_full_close 판단: 이번 delta 청산 후 잔량 0 인가
            # AND 이번 이벤트가 status=FILLED (PARTIALLY_FILLED 면 후속 이벤트 더 옴 — 부분 청산 처리)
            is_full_close = (remaining_abs <= Decimal("0.00000001")) and (order.status == "FILLED")

            if is_full_close:
                # 2026-05-08 #120 fix (defense-in-depth): is_full_close 가 True 라도
                # 거래소 실제 포지션을 한 번 더 확인. DB qty 가 stale 인 경우 (예:
                # 직전 다른 EXIT 이벤트가 race 로 차감 누락) 우리가 close 한 양보다
                # 더 큰 포지션이 거래소에 남아있을 수 있음.
                # → REENTRY_READY 로 잘못 마킹하면 다음 zombie scan 에서 orphan 감지 → KS.
                # 실제 잔량 > 0 이면 partial 로 처리하고 다음 cycle 에 reconcile 가 정정.
                actual_remaining = self._fetch_actual_position_qty(strategy)
                if actual_remaining is None:
                    # ══════════════════════════════════════════════════════════
                    # 🚨 Fix 167 (2026-08-26): 조회 실패(None)를 「잔량 0」과 똑같이
                    # 취급하고 있었다. 옛 조건은
                    #     if actual_remaining is not None and actual_remaining > 0:
                    # 이라 None 이면 else 로 떨어져 qty=0 + REENTRY_READY 를 찍었다.
                    # 즉 **바로 위 주석이 설명하는 그 방어가, API 장애 때 사라진다.**
                    # (오늘 실제로 418 IP ban 이 있었다 = 이 경로가 살아 있었다.)
                    # 결과: 거래소엔 포지션이 남았는데 DB 는 종료 → 고아 → 계정 KS.
                    #
                    # 확인 못 했으면 아무것도 확정하지 않는다. status/qty 를 그대로 두면
                    # strategy 가 ACTIVE 로 남아 고아로 오인되지 않고, reconcile(2분)이
                    # 자기 조회로 정정한다.
                    # ══════════════════════════════════════════════════════════
                    logger.warning(
                        "[Fix167] %s %s EXIT FILLED 전체청산 판정 보류 — 거래소 잔량 확인 실패. "
                        "status/qty 미변경, reconcile 이 정정 예정 (strategy=%s)",
                        strategy.symbol, strategy.side, strategy.id,
                    )
                    self.db.add(RiskEvent(
                        strategy_instance_id=strategy.id,
                        event_type="EXIT_FULL_CLOSE_UNVERIFIED",
                        severity="WARN",
                        title="⚠️ 전체청산 판정 보류 — 거래소 잔량 확인 실패",
                        message=(
                            "DB 상 잔량 0 이지만 거래소 조회에 실패해 확정하지 않았습니다. "
                            "확인 없이 종료 처리하면 거래소 포지션이 고아가 되어 "
                            "계정 전체 Kill-Switch 가 걸립니다. "
                            "다음 reconcile 사이클(≤2분)이 재평가합니다."
                        ),
                        event_payload={
                            "delta_executed": str(delta_abs),
                            "db_cur_qty_before": str(cur_qty_abs),
                            "order_client_id": order.client_order_id,
                        },
                    ))
                elif actual_remaining > Decimal("0.00000001"):
                    # 거래소엔 아직 포지션 있음 — REENTRY_READY 차단, partial 로 처리
                    sign = Decimal("-1") if strategy.side == "SHORT" else Decimal("1")
                    strategy.current_position_qty = (actual_remaining * sign).quantize(Decimal("0.00000001"))
                    self.db.add(RiskEvent(
                        strategy_instance_id=strategy.id,
                        event_type="EXIT_FULL_CLOSE_MISMATCH",
                        severity="WARN",
                        title="⚠️ EXIT FILLED 'is_full_close' 차단 — 거래소 잔량 존재",
                        message=(
                            f"DB 는 잔량 0 으로 판단했으나 거래소에 {actual_remaining} 남음. "
                            f"REENTRY_READY 마킹 차단 + DB qty 정정. 다음 cycle 재평가."
                        ),
                        event_payload={
                            "delta_executed": str(delta_abs),
                            "db_cur_qty_before": str(cur_qty_abs),
                            "actual_remaining": str(actual_remaining),
                            "order_client_id": order.client_order_id,
                        },
                    ))
                else:
                    # 정상 — qty/unrealized 0, status 전환
                    strategy.current_position_qty = Decimal("0")
                    strategy.unrealized_pnl = Decimal("0")

                    # ⚠️ exit_snapshot 저장 (사장님 lifecycle 학습!) = StrategyInstance에
                    # strategy_config 필드 없음! → 롤백! 다음 세션에 = 다른 방법 (StrategySuggestion)!

                    # 🎯 Agent 검증 fix (2026-08-22): 마틴게일 재진입 카운터 리셋 훅!
                    # 사장님 지적: "마틴게일 잘 작동하는지 점검!"
                    # Agent 진단: TP 익절 시 = _reset_reentry_count 안 됨! (7일 TTL만!)
                    # = 다음 실패 시 = 잘못된 배수 (2.25x!) 적용 위험!
                    # Fix: 익절 (realized_pnl > 0) 시 = 카운터 리셋!
                    try:
                        _final_pnl = float(strategy.realized_pnl or 0)
                        if _final_pnl > 0 and self.is_primary:   # 🔐 3a: 서브 청산이 주 계정 카운터를 지우지 않게
                            from app.workers.auto_bb_breakdown_worker import _reset_reentry_count
                            _reset_reentry_count(strategy.symbol, strategy.side)
                            logger.info(
                                "[reentry_reset] 🎯 익절! 카운터 리셋: %s %s (PnL=%.2f)",
                                strategy.symbol, strategy.side, _final_pnl,
                            )
                    except Exception as _reset_e:
                        logger.debug("reentry 카운터 리셋 실패 (fail-open): %s", _reset_e)

                    # 🎯 사장님 CRITICAL 요구 (2026-08-21): 청산 즉시 = 재진입 판단!
                    # 사장님 지적: "모니터링 1분더 너무 긴것같은데 방법을 찾아줘"
                    # = stream 이벤트 기반 = 초 단위 즉시!
                    # 비동기 (thread!) = stream 처리 지연 X!
                    try:
                        import threading
                        if not self.is_primary:   # 🔐 3a: 서브계정 청산은 주 계정 재진입 판단을 부르지 않는다
                            raise RuntimeError("sub stream")
                        threading.Thread(
                            target=_trigger_realtime_reentry_async,
                            daemon=True,
                            name=f"rt-reentry-{strategy.symbol}",
                        ).start()
                    except Exception as _rte:
                        logger.debug("realtime reentry trigger 실패 (fail-open): %s", _rte)
                    # status 전환:
                    #   COMPLETED  : _execute_take_profit 가 이미 마킹 → 보존
                    #   STOPPING   : 사용자 「수동 정지」 → STOPPED (좀비 방지)
                    #   기타       : TP/SL 자동 청산 →
                    #     🌟 v131 신 (2026-08-09 사장님!): retry_after_liquidation_enabled?
                    #        → 다음 단계 있음 = LIQUIDATED_WAITING_RETRY (대기!)
                    #        → 없음 = REENTRY_READY (기존!)
                    #     아니면 = REENTRY_READY (기존!)
                    # ═══════════════════════════════════════════════════════
                    # 🚨 Fix 295 (2026-09-02): **청산가를 항상 남긴다.**
                    #
                    #   `last_liquidation_price` 는 재진입 워커가 「반등 시작점」을
                    #   재는 기준가다. 그런데 지금까지 이 값을 쓰는 곳이
                    #   아래 v131 분기 **한 곳뿐**이었다 —
                    #   `retry_after_liquidation_enabled=True` **이면서 다음 단계가
                    #   있을 때만**. 일반 손절(STOPPED/REENTRY_READY)은 안 채웠다.
                    #
                    #   결과: 재진입 후보 **19건 중 19건이 결손**이었고, 워커가
                    #   평단(avg_entry)으로 대체해 반등률을 쟀다. 그러면 LONG 은
                    #   「평단보다 위로 올라가야」 재진입한다 = **싸게 사는 게 아니라
                    #   비싸게 산다**. 사장님 「짧은 손절 후 적당한 시점에 재진입」의
                    #   정반대다. 실제로 로그가 -5.61% / -6.90% 처럼 찍히며
                    #   16건 전부 `rebound_too_small` 로 막혀 있었다.
                    #
                    #   ⚠️ 여기서 남기는 값은 **실제 청산 체결가**다. 이름이
                    #      liquidation 이지만 강제청산가가 아니라 「직전 청산가」다
                    #      (stage_trigger_worker:486 주석도 그렇게 읽는다).
                    # ═══════════════════════════════════════════════════════
                    try:
                        if order.avg_price and float(order.avg_price) > 0:
                            strategy.last_liquidation_price = Decimal(str(order.avg_price))
                    except Exception as _lqe:      # 기록 실패가 청산을 막으면 안 된다
                        logger.debug("[Fix295] 청산가 기록 실패 (계속): %s", _lqe)

                    if strategy.status in ("COMPLETED", "STOPPED"):
                        # Fix 578: 종료 버튼(Fix 566)이 체결 알림보다 먼저 STOPPED 로 확정할 수 있다 —
                        #   그때 REENTRY_READY 로 덮어쓰면 사람이 종료한 전략이 재진입 대기가 된다 (#4698 CLOUSDT).
                        pass
                    elif strategy.status == "STOPPING":
                        strategy.status = "STOPPED"
                        strategy.stopped_at = datetime.now(timezone.utc)
                    else:
                        # 🌟 v131: 청산 후 자동 재진입 옵션 확인!
                        _use_retry_flow = False
                        try:
                            if getattr(strategy, "retry_after_liquidation_enabled", False):
                                # 다음 단계 존재 확인! (StrategyStagePlan은 모듈 최상단에서 import됨!)
                                _next_stage_no = int(strategy.current_stage or 0) + 1
                                _next_plan = self.db.execute(
                                    select(StrategyStagePlan)
                                    .where(StrategyStagePlan.strategy_instance_id == strategy.id)
                                    .where(StrategyStagePlan.stage_no == _next_stage_no)
                                ).scalar_one_or_none()

                                if _next_plan:
                                    # 다음 단계 있음 = 재진입 대기!
                                    strategy.status = "LIQUIDATED_WAITING_RETRY"
                                    # 청산가 저장 (다음 트리거 계산 기준!)
                                    if order.avg_price:
                                        try:
                                            strategy.last_liquidation_price = Decimal(str(order.avg_price))
                                        except Exception:
                                            pass
                                    _use_retry_flow = True
                                    logger.info(
                                        "[v131 retry] 🔄 %s #%s = LIQUIDATED_WAITING_RETRY! "
                                        "청산가=%s, 다음 stage=%s, 트리거%%=%s",
                                        strategy.symbol, strategy.id,
                                        order.avg_price, _next_stage_no,
                                        strategy.retry_trigger_pct,
                                    )
                                    # Telegram 알림!
                                    try:
                                        from app.services.notification_service import NotificationService
                                        NotificationService(self.db).send_system_alert(
                                            title=f"🔄 [자동 재진입 대기] {strategy.symbol} {strategy.side}",
                                            body=(
                                                f"💼 전략 #{strategy.id} = 청산 완료 → 다음 단계 대기!\n"
                                                f"  청산가: {order.avg_price}\n"
                                                f"  다음 stage: {_next_stage_no}\n"
                                                f"  트리거: ±{strategy.retry_trigger_pct}% (레버리지 무관!)\n"
                                                f"  진입 시 자본: {_next_plan.planned_capital} USDT (세팅 그대로!)\n"
                                                f"  = 청산가 기준 트리거 도달 시 자동 진입!"
                                            ),
                                        )
                                    except Exception as _te:
                                        logger.warning("[v131 retry] Telegram 실패: %s", _te)
                        except Exception as _re:
                            logger.warning("[v131 retry] 판정 실패 → REENTRY_READY fallback: %s", _re)

                        if not _use_retry_flow:
                            # 기존 = REENTRY_READY!
                            strategy.status = "REENTRY_READY"
                            strategy.reentry_ready = True
            else:
                # 부분 청산 — delta 만큼 차감 (cur_qty - delta_abs).
                # status / reentry_ready 는 그대로 (TP partial 진행 중 또는 PARTIAL 후속 대기).
                #
                # 2026-06-02 fix (사장님 발견 MYXUSDT alert 3회):
                #   ACCOUNT_UPDATE 가 정확한 pa 로 먼저 갱신 후 ORDER_TRADE_UPDATE 가 또
                #   delta 차감 → 중복 차감 (DB -408 vs 거래소 -611, 정확히 TP2 청산량 203 차이).
                #   해결: partial 청산도 actual_position REST 호출로 정확한 잔량 사용.
                #   REST 1회 추가 부담 < 동기화 정확성. failure 시 기존 delta 차감 fallback.
                sign = Decimal("-1") if strategy.side == "SHORT" else Decimal("1")
                actual_remaining_partial = self._fetch_actual_position_qty(strategy)
                if actual_remaining_partial is not None:
                    # Binance 실 잔량 우선 — ACCOUNT_UPDATE 와 충돌 회피
                    strategy.current_position_qty = (actual_remaining_partial * sign).quantize(Decimal("0.00000001"))
                else:
                    # REST 실패 fallback — 기존 delta 차감
                    strategy.current_position_qty = (remaining_abs * sign).quantize(Decimal("0.00000001"))
                # unrealized_pnl 은 다음 ACCOUNT_UPDATE 가 갱신
            # 실현 손익 누적 — delta 기반 (이번 이벤트 신규 체결분만 PnL 반영).
            # 2026-06-02 (#11 fix): commission 즉시 차감 — 이전엔 gross PnL 만 누적해서
            # realized_pnl_sync_worker (매 1분) 가 보정할 때까지 사장님 화면에 부정확 표시.
            # 이제 ORDER 이벤트 처리 시 즉시 net (gross - commission) 누적.
            try:
                if order.avg_price and strategy.avg_entry_price and delta_abs > 0:
                    avg_entry = Decimal(str(strategy.avg_entry_price))
                    exit_px = Decimal(str(order.avg_price))
                    qty = delta_abs  # 누적이 아닌 delta!
                    if strategy.side == "LONG":
                        realized_delta = qty * (exit_px - avg_entry)
                    else:
                        realized_delta = qty * (avg_entry - exit_px)
                    # commission 차감 — USDT 수수료만 (BNB 는 mark price 환산 필요 → 별도 task).
                    # 사장님 setup = 거의 USDT 수수료. BNB Burn 사용 시 0 으로 처리 (보수적).
                    commission_str = mapped.get("commission") or "0"
                    commission_asset = (mapped.get("commission_asset") or "").upper()
                    commission_usdt = Decimal("0")
                    try:
                        if commission_asset == "USDT":
                            commission_usdt = Decimal(str(commission_str))
                    except Exception as _e:
                        logger.warning("[#13] EXIT commission Decimal 변환 실패 strategy=%s raw=%r: %s", strategy.id, commission_str, _e)
                        commission_usdt = Decimal("0")
                    realized_delta = realized_delta - commission_usdt
                    prev_realized = Decimal(str(strategy.realized_pnl or 0))
                    strategy.realized_pnl = (prev_realized + realized_delta).quantize(Decimal("0.01"))
                    # 🌟 v131 (2026-08-09 사장님!): 누적 실현 손실 (참조 통계!)
                    # = 재진입 대기 상태 확인 & UI 표시용 (자본 차감 X!)
                    if realized_delta < 0:
                        try:
                            _cum_prev = Decimal(str(strategy.cumulative_realized_loss or 0))
                            strategy.cumulative_realized_loss = (_cum_prev + abs(realized_delta)).quantize(Decimal("0.00000001"))
                        except Exception as _cle:
                            logger.warning("[v131] cumulative_realized_loss 누적 실패 strategy=%s: %s", strategy.id, _cle)
                    # 2026-05-04 v2: 일일 손실 한도 incremental 누적.
                    # daily_loss_aggregator 의 v1 한계 (realized 누적 안 됨) 보완.
                    # account_daily_risk_limit 의 오늘 row 에 realized_delta 추가.
                    # 누적 실패해도 ledger 본 흐름은 정상 처리 (try/except 격리).
                    try:
                        from app.services.account_daily_loss_limiter import (
                            AccountDailyLossLimiterService,
                        )
                        AccountDailyLossLimiterService(self.db).add_realized_delta(
                            exchange_account_id=strategy.exchange_account_id,
                            realized_delta=realized_delta,
                        )
                    except Exception as _e:
                        logger.warning("[#13] AccountDailyLossLimiter add_realized_delta 실패 strategy=%s acc=%s: %s", strategy.id, strategy.exchange_account_id, _e)
            except Exception as _e:
                logger.warning("[#13] EXIT realized_pnl 계산 전체 실패 strategy=%s order=%s: %s", strategy.id, order.client_order_id, _e)
        self.db.commit()

    def handle_account_update(self, payload: dict) -> None:
        user_stream_events_total.labels(event_type="ACCOUNT_UPDATE").inc()
        mapped = map_account_update_event(payload)
        # 같은 symbol+side 로 active 한 strategy 가 여러 개일 수 있으므로
        # 종료된 상태 (REENTRY_READY/CLOSED/STOPPING) 는 제외하고 가장 최근 것 1개만 매칭.
        # status 가 종료에 가까운 4종을 제외하고 created_at desc 로 첫 번째.
        _CLOSED_STATUSES = {"REENTRY_READY", "CLOSED", "STOPPING", "COMPLETED"}
        for pos in mapped["positions"]:
            symbol = pos.get("s")
            position_side = pos.get("ps")
            strategy = (
                self.db.execute(
                    select(StrategyInstance)
                    .where(
                        StrategyInstance.symbol == symbol,
                        StrategyInstance.side == position_side,
                        StrategyInstance.status.notin_(_CLOSED_STATUSES),
                        *([StrategyInstance.exchange_account_id == self.account_id] if self.account_id is not None else []),
                    )
                    .order_by(StrategyInstance.id.desc())
                    .limit(1)
                )
                .scalars()
                .first()
            )
            if not strategy:
                continue
            # 🚨 2026-06-22 사장님 critical fix (v51 ROOT CAUSE — "또 2단계가 진행되지 않았어"):
            # ACCOUNT_UPDATE payload 엔 markPrice 가 없어 옛 코드는 mark_price=None 으로 스냅샷 생성.
            # 그런데 ACCOUNT_UPDATE 는 포지션 변동 시마다 발생 → 이 None 스냅샷이 "latest" 가 되어
            # reconcile(2분 주기) 가 채운 mark_price 를 곧바로 덮어버림 (= 1시간+ None 지속 원인).
            # → latest snapshot.mark_price 를 읽는 4개 worker 가 동시에 silent skip:
            #   stage_trigger(2단계 자동 진입 차단) / liquidation_risk(청산 감시 꺼짐) /
            #   tp_miss_detector / setting_preservation. = 사장님 헌법 "silent bug 금지" 위반.
            # fix: 스냅샷 생성 시점의 Redis 실시간 캐시(markPrice@1s) 로 채움 → latest 가 더 이상
            #   None 으로 오염 X (= 4개 reader 동시 치유, 헌법 6번 단일 진실). 캐시 miss 시만 None.
            _cached_mark = get_mark_price(symbol)
            self.db.add(Position(strategy_instance_id=strategy.id, symbol=symbol, side=strategy.side, position_side=position_side, entry_price=Decimal(str(pos.get("ep"))) if pos.get("ep") else None, break_even_price=Decimal(str(pos.get("bep"))) if pos.get("bep") else None, mark_price=_cached_mark, liquidation_price=strategy.liquidation_price, position_amt=Decimal(str(pos.get("pa"))) if pos.get("pa") else None, isolated_margin=Decimal(str(pos.get("iw"))) if pos.get("iw") else None, unrealized_pnl=Decimal(str(pos.get("up"))) if pos.get("up") else None, margin_type=pos.get("mt"), leverage=strategy.leverage, source="ACCOUNT_UPDATE"))
            # 🚨 Fix 105 C (2026-08-26) ROOT CAUSE — 재진입 no_stop_price 21건의 진범!
            # 옛 코드: `Decimal(str(pos.get("ep"))) if pos.get("ep") else 기존값`
            #   → mapper 가 Binance payload 를 raw 로 넘기므로 ep 는 **문자열**.
            #     완전 청산 시 오는 ep="0.0" 은 파이썬에서 **truthy** → 가드를 통과해
            #     avg_entry_price 에 Decimal("0.0") 를 기록! (= 평단 파괴!)
            #   → "값 없으면 보존" 의도가 "청산되면 평단 삭제" 로 정반대 동작.
            #   → realtime_reentry_worker 가 기준가(평단) 를 잃고 재진입 전멸.
            # 바로 옆 reconcile_worker.py 는 `if exchange_entry_price > 0 else 기존값`
            # 으로 이미 올바르게 가드 중 = 여기만 누락 (헌법 「대칭성」 위반!).
            # fix: 문자열이든 숫자든 **파싱 후 > 0 일 때만** 덮어쓴다.
            try:
                _ep_raw = pos.get("ep")
                _ep_dec = Decimal(str(_ep_raw)) if _ep_raw not in (None, "") else None
            except (InvalidOperation, ValueError, TypeError):
                _ep_dec = None
            if _ep_dec is not None and _ep_dec > 0:
                strategy.avg_entry_price = _ep_dec
            # else: 평단 보존! (청산 ep=0 로 삭제 금지 = Fix 105 C!)
            strategy.current_position_qty = Decimal(str(pos.get("pa"))) if pos.get("pa") else Decimal("0")
            # 🚨 Fix 198 (2026-08-28): 진입 시각 기록 — **학습 전용**.
            #   StrategyInstance.started_at 은 지금까지 **채우는 코드가 없어 전건 NULL** 이었고,
            #   그래서 보유 시간을 한 번도 잴 수 없었다 (「짧게 살고 죽은 거래」 판별 불가).
            #   포지션이 실제로 열린 순간(잔량 > 0)에 한 번만 기록한다. 덮어쓰지 않는다.
            #   ⚠️ 이 값을 읽는 time_reverse_exit_worker(4시간 강제청산)는 Fix 198 에서
            #     스케줄러 등록을 제거했다 — 그래서 이 기록이 매매를 켜지 않는다.
            #     grace period(stage_trigger:546)는 양쪽 분기 모두 continue 라 동작 무변경.
            if strategy.started_at is None and strategy.current_position_qty != 0:
                strategy.started_at = datetime.now(timezone.utc)
            strategy.unrealized_pnl = Decimal(str(pos.get("up"))) if pos.get("up") else Decimal("0")
        self.db.commit()

    def _fetch_actual_position_qty(self, strategy) -> Decimal | None:
        """거래소 실제 포지션 잔량 (절대값) 반환. 실패 시 None.

        2026-05-08 #120 fix: stream EXIT FILLED 처리 시 is_full_close 판정의
        defensive check 용. DB qty 기준으로 잔량 0 이라 판단해도, 거래소에
        실제로 포지션이 남아있으면 REENTRY_READY 마킹 차단.

        실패 시 (API 에러, 계정 비활성 등) None 반환 — caller 가 기존 동작 유지.
        외부 호출이라 실패 가능성 무시 못함, fail-soft.
        """
        try:
            from app.core.crypto import decrypt_text
            from app.integrations.binance.client import BinanceClient
            from app.repositories.exchange_account_repository import ExchangeAccountRepository
            account = ExchangeAccountRepository(self.db).get(strategy.exchange_account_id)
            if not account or not account.is_active:
                return None
            client = BinanceClient(
                api_key=decrypt_text(account.api_key_enc),
                api_secret=decrypt_text(account.api_secret_enc),
                is_testnet=account.is_testnet,
            )
            risk = client.get_position_risk(symbol=strategy.symbol)
            if isinstance(risk, dict):
                risk = [risk]
            for p in risk:
                if p.get("symbol") == strategy.symbol and p.get("positionSide") == strategy.side:
                    amt = Decimal(str(p.get("positionAmt", "0")))
                    return amt.copy_abs()
            return Decimal("0")  # 매칭 항목 없으면 잔량 0
        except Exception as _e:
            logger.warning("[#13] _fetch_actual_position_qty 실패 strategy=%s symbol=%s: %s", strategy.id, strategy.symbol, _e)
            return None  # fail-soft

    def handle_listen_key_expired(self, payload: dict) -> None:
        # 🌟 2026-06-09 사장님 critical UX fix:
        # listenKey 만료 = Binance 24시간 표준 자동 만료 (= 정상 동작!)
        # consumer 가 자동 재연결 (binance_user_stream_consumer.py while True)
        # = CRITICAL 아닌 INFO 격하 + 친절한 메시지 (= 사장님 안심)
        user_stream_events_total.labels(event_type="listenKeyExpired").inc()
        self.db.add(RiskEvent(
            strategy_instance_id=None,
            event_type="LISTEN_KEY_EXPIRED",
            severity="INFO",  # CRITICAL → INFO (= Binance 표준 자동 동작)
            title="🔄 Binance 24시간 자동 만료 (정상)",
            message="Binance 표준 자동 만료 - 자동 재연결 진행 중 (= 사장님 행동 X, 안심하세요)",
            event_payload=payload,
        ))
        self.db.commit()

    def handle_listen_key_renewed(self) -> None:
        """🌟 2026-06-09 신 메서드: listenKey 자동 재발급 성공 시 호출.
        = 사장님 화면에 "✅ 복구됨" 알림 = 안심
        """
        user_stream_events_total.labels(event_type="listenKeyRenewed").inc()
        self.db.add(RiskEvent(
            strategy_instance_id=None,
            event_type="LISTEN_KEY_RENEWED",
            severity="INFO",
            title="✅ user-stream 자동 복구 완료",
            message="Binance user-stream 재연결 성공 - 정상 주문 처리 가능",
            event_payload={},
        ))
        self.db.commit()
