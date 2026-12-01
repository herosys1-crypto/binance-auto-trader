# 기존 자동 로직 감추기 (Fix 499 · 2026-12-01)

> **[핵심 요약]** 기존 자동 로직은 지우지 않고 **기본 감춤**. 스위치 하나(`legacy_logic_visible`, 기본 0)로 기존 잡 실행과 화면 카드를 같이 감추고/보인다. 사장님이 만든 인스턴스에 작용하는 잡·주문 인프라·가상매매 엔진·새 급등 정점 그림자는 늘 돈다.

## 사장님 지시 (verbatim)
> 기존로직을 삭제보다는 감출수 있게 해줘 기본 감춰주고

## 감추는 잡 (실행 안 함 · 코드·설정·DB 그대로)
- 자동 진입·신호 알림: reentry_alert · pump_bb_watcher · realtime_watchlist · realtime_reentry · long_bottom_detector · auto_long_at_bottom · unified_15m_entry · pump_split · bb_mid_line · resistance_reversal · auto_short_at_top · surge_peak_ladder · external_strategies · bb_swing · rule_families · pump_top_detector · pump_dump_early_detector · bb_upper_breakout_short · macd_reversal_15m · peak_break_reversal
- 제안·학습: suggestion_daily_predict · suggestion_cleanup · suggestion_auto_execute · daily_briefing · pattern_learning · chart_pattern_scan · failure_pattern_analyzer
- 12/16 UTC 부터(12/15 판정 뒤): strategy_council · verdict_report · direction_engine · ichikijun_lab

## 늘 도는 것
사장님 인스턴스: auto_reentry · success_pyramiding · ladder_restart · managed_symbols · scheduled_entry · ichikijun_exit · ichikijun_board · stage_trigger · pump_profile(배지) · emapb_watch(수동 매매 알림) / 인프라: tp_sl · position_reconcile · 킬스위치·하루 손실·청산 위험·점검 워커 / 가상매매 엔진 paper_trading / 새 pump_flip.

## 화면
- 메인: 기존 로직 카드 7개(live-pump-dump · strategy-suggestions · learn-analyze-combined · strategy-council · ichikijun-lab · pump-bb-alerts · reentry-alerts) 기본 감춤 · 위쪽 「기존 로직: 감춤 [보이기]」 버튼(확인 뒤 저장 · 스케줄러 1분 안 적용).
- 관제실: 「기존 자동 로직 보이기·실행」 스위치. 사무실: 감춘 잡은 「꺼짐」·「해당 없음」.

## 되돌리기
스위치를 1 로 → 다음 회차부터 기존 잡 실행 + 카드 보임. 백업 태그 `backup/pre-short-rebuild-2026-12-01`.
