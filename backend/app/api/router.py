from fastapi import APIRouter
from app.api.v1.auth import router as auth_router
from app.api.v1.strategies import router as strategies_router
from app.api.v1.orders import router as orders_router
from app.api.v1.positions import router as positions_router
from app.api.v1.events import router as events_router
from app.api.v1.admin import router as admin_router
from app.api.v1.exchange_accounts import router as exchange_accounts_router
from app.api.v1.symbols import router as symbols_router
from app.api.v1.market import router as market_router
from app.api.v1.reentry_alerts import router as reentry_alerts_router
from app.api.v1.pump_bb_alerts import router as pump_bb_alerts_router  # 🌟 v131 급등+BB중단!
from app.api.v1.ema_pullback import router as ema_pullback_router  # 🗓 Fix 424 EMA 추세 눌림 준비·신호 보드
from app.api.v1.ichikijun_lab import router as ichikijun_lab_router  # 🗾 Fix 465 일목 기준선 변형 실험실 순위표
from app.api.v1.strategy_council import router as strategy_council_router  # 🧑‍⚖️ Fix 430 전략 운영팀 성적표
from app.api.v1.pump_flip import router as pump_flip_router  # 🧪 Fix 500 급등 정점 그림자 현황
from app.api.v1.bdiv import router as bdiv_router  # 🔻 Fix 586 4시간봉 약세 다이버전스 감시 목록
from app.api.v1.strategy_activity import router as strategy_activity_router  # 📨 Fix 517 인스턴스 알림·진행
from app.api.v1.strategy_suggestions import router as strategy_suggestions_router  # 🌟 v132 전략 제안!
from app.api.v1.suggestion_profiles import router as suggestion_profiles_router  # 🌟 v132 프로필!
from app.api.v1.analysis import router as analysis_router  # 🌟 v133c 심볼/전략 상세 분석!
from app.api.v1.live_pump_dump import router as live_pump_dump_router  # 🌟 v133d 급등락 실시간 진입!
from app.api.v1.trade_learning import router as trade_learning_router  # 🎓 v134 학습 + TP/SL 조정 제안!
from app.api.v1.chart_patterns import router as chart_patterns_router  # 📊 v152 차트 패턴 학습!
from app.api.v1.chart_learning import router as chart_learning_router  # 📚 Fix 353 차트 학습 일지
from app.api.v1.paper_trading import router as paper_trading_router  # 🧪 Fix 361 가상 매매 학습
from app.api.v1.managed_symbols import router as managed_symbols_router  # 🧭 Fix 365 심볼 관리 재진입
from app.api.v1.bb_middle_scan import router as bb_middle_scan_router  # ⚖ v159 BB middle ±5%!
from app.api.v1.pattern_learning import router as pattern_learning_router  # 🎓 v187 패턴 학습!
from app.api.v1.multi_timeframe_scan import router as multi_timeframe_scan_router  # 🎯 v189 MTA!
from app.api.v1.realtime_monitor import router as realtime_monitor_router  # 🎯 v200 실시간 모니터링!
from app.api.v1.orchestra_status import router as orchestra_status_router  # 🎼 v206 P3 오케스트라!
from app.api.v1.terminal import router as terminal_router  # 🖥 선물거래 터미널 (터미널 화면 전용 집계)
from app.api.v1.newpeak_live import router as newpeak_live_router  # 🪜 Fix 599
from app.api.v1.bundle_live import router as bundle_live_router  # 🧺 Fix 603
from app.api.v1.horizon_team import router as horizon_team_router  # 🧭 Fix 608
from app.api.v1.auto_control import router as auto_control_router  # 🎛 Fix 374 자동매매 관제실

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(auth_router)
api_router.include_router(strategies_router)
api_router.include_router(orders_router)
api_router.include_router(positions_router)
api_router.include_router(events_router)
api_router.include_router(admin_router)
api_router.include_router(exchange_accounts_router)
api_router.include_router(symbols_router)
api_router.include_router(market_router)
api_router.include_router(reentry_alerts_router)  # 🌟 v130 신 재진입 알람!
api_router.include_router(pump_bb_alerts_router)  # 🌟 v131 신 급등+BB중단 알람!
api_router.include_router(ema_pullback_router)  # 🗓 Fix 424
api_router.include_router(ichikijun_lab_router)  # 🗾 Fix 465
api_router.include_router(strategy_council_router)  # 🧑‍⚖️ Fix 430
api_router.include_router(pump_flip_router)  # 🧪 Fix 500
api_router.include_router(newpeak_live_router)  # 🪜 Fix 599
api_router.include_router(bundle_live_router)  # 🧺 Fix 603
api_router.include_router(horizon_team_router)  # 🧭 Fix 608
api_router.include_router(bdiv_router)  # 🔻 Fix 586
api_router.include_router(strategy_activity_router)  # 📨 Fix 517
api_router.include_router(strategy_suggestions_router)  # 🌟 v132 전략 제안!
api_router.include_router(suggestion_profiles_router)  # 🌟 v132 제안 프로필!
api_router.include_router(analysis_router)  # 🌟 v133c 심볼/전략 상세 분석!
api_router.include_router(live_pump_dump_router)  # 🌟 v133d 급등락 실시간 진입!
api_router.include_router(trade_learning_router)  # 🎓 v134 학습 + TP/SL 조정 제안!
api_router.include_router(chart_patterns_router)  # 📊 v152 차트 패턴 학습!
api_router.include_router(chart_learning_router)  # 📚 Fix 353 차트 학습 일지 (읽기 전용)
api_router.include_router(paper_trading_router)  # 🧪 Fix 361 가상 매매 학습 (읽기 전용, 실주문 0건)
# 🧭 Fix 365 심볼 관리 재진입
api_router.include_router(managed_symbols_router)
api_router.include_router(bb_middle_scan_router)  # ⚖ v159 BB middle ±5%!
api_router.include_router(pattern_learning_router)  # 🎓 v187 성공/실패 패턴 학습!
api_router.include_router(multi_timeframe_scan_router)  # 🎯 v189 Multi-Timeframe!
api_router.include_router(realtime_monitor_router)  # 🎯 v200 실시간 모니터링!
api_router.include_router(orchestra_status_router)  # 🎼 v206 P3 오케스트라 상태!
api_router.include_router(terminal_router)  # 🖥 선물거래 터미널 (/static/perp-terminal.html)
api_router.include_router(auto_control_router)  # 🎛 Fix 374 자동매매 관제실 (/static/auto-control.html)
