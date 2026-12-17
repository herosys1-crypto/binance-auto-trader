# 기회 지도 L1 반등 초입 LONG (zone_l1_rebound_long)

> 목록 A(우리가 만든 로직) 전략 카드 · 2026-12-17 · 기획 [[STRATEGY_REBUILD_PLAN_2026-12-17]] 2절 양식 · 코드 기본값 기준(운영 DB 안 봄) · 코드에서 확인 못 한 숫자는 「미확인」

- 출처: 기회 지도(Fix 379, 9/19) — 가상만
- 아이디어: 4시간 볼밴 하단 밖 종가가 1~7봉 전(4~28시간)이면 급락 뒤 반등 초입 LONG.
- 방향·판정 봉: LONG · 1h 마감 + 4h
- 진입 수식: 1시간 마감 봉에서만 · `chart_state.bb_state(4H 60봉)` 의 bars_since_below_lower 가 1 이상 7 이하
- 손절 / 익절 / 기한: 가상 측정 잣대: 일지 라벨(`chart_learning.sim`) = 레버 2 · SL −5% ROI · TP +15% ROI · 12h · 같은 봉 둘 다 닿으면 손절. 가상매매 live 엔진 = 단일 10U · TP 15/20/25/30 · 손절 −25 (`rule_families` 주석). (규칙 가족 없음)
- 지금 상태: 가상 규칙만(실주문 가족 없음)
- 기존 증거: 기회 지도 무작위 대비 10일 중 10일 우세 · 승률 64% · 손절률 3% · ROI 발견 +1.58 / 검증 +4.48(`opportunity_zones` 주석) · **10/16 폐기 권고**(「전 전략 검토 2026-10-16」 기회지도 L1)
- 검정 함수: **ctx 어댑터 필요 — 이미 있음**: `app.services.paper_trading.Series.build(kl15, kl4h).ctx(j)` → `app.services.chart_learning.RULES` 중 해당 Rule 의 `fn(ctx)` (또는 `paper_trading.evaluate_rules(series, j)` 로 전체 규칙 한 번에). kl15·kl4h = 6필드 완성봉. — Rule 키 `zone_l1_rebound_long`
- 손익비 메모: 가상 일지 잣대는 SL 5 / TP 15 = 3R (실주문 청산과 다름 — 같은 R:R 로 재검정 필요)
