# 실매매 정점 확인 SHORT (confirm_peak_111 · rf_confirm_peak)

> 목록 A(우리가 만든 로직) 전략 카드 · 2026-12-17 · 기획 [[STRATEGY_REBUILD_PLAN_2026-12-17]] 2절 양식 · 코드 기본값 기준(운영 DB 안 봄) · 코드에서 확인 못 한 숫자는 「미확인」

- 출처: Fix 111 `peak_confirmation.confirm_peak`(모든 진입 경로 공통 게이트) · 규칙 가족 9/15
- 아이디어: 15분 반복 상승 2회 이상 + RSI·MACD·CCI 중 2개 이상 꺾이면 정점 확인.
- 방향·판정 봉: SHORT · 15m
- 진입 수식: `confirm_peak(bc, symbol, 'SHORT')`: 15m 반복 상승(스윙) ≥ 2(MIN_PEAK_COUNT_15M) + RSI/MACD/CCI 꺾임 ≥ 2/3 — 지표별 세부 문턱은 `ChartAnalyzer` 경유(미확인) · **데이터 부족·예외면 통과(fail-open)**
- 손절 / 익절 / 기한: 가상 측정 잣대: 일지 라벨(`chart_learning.sim`) = 레버 2 · SL −5% ROI · TP +15% ROI · 12h · 같은 봉 둘 다 닿으면 손절. 가상매매 live 엔진 = 단일 10U · TP 15/20/25/30 · 손절 −25 (`rule_families` 주석). rf: 분할(entry 기본 split): 1·2·3차 증거금 10/100/200 · 심도 3/5/7% · 평단 ROI −10% 전량 손절 · TP1 ROI 5%(TP2~4 = 10/15/20) 25%씩 · TP1 뒤 고점 대비 3% 되돌림 잔량 청산 · 레버 2 · 기한 없음(엔진 기본, 별도 기한 코드 미확인)
- 지금 상태: 가상 규칙 기록 중 · rf 코드 기본 shadow(10/16 운영 off) · 규칙 가족 잡(`rule_families`)도 `LEGACY_JOBS` 에 있어 기본 감춤이면 실주문·그림자 기록 모두 안 돈다. 가상 규칙(`paper_trading` 워커)은 감춤 대상이 아니라 계속 기록된다.
- 기존 증거: Day 2 일지 UP24 1,050 심볼-일 첫 발동 n=3,242 평균 −0.32(기준선 −0.71)(`chart_learning` 주석) · **10/16 폐기**: 필터 안 순수익 −0.19%
- 검정 함수: **ctx 어댑터 필요 — 이미 있음**: `app.services.paper_trading.Series.build(kl15, kl4h).ctx(j)` → `app.services.chart_learning.RULES` 중 해당 Rule 의 `fn(ctx)` (또는 `paper_trading.evaluate_rules(series, j)` 로 전체 규칙 한 번에). kl15·kl4h = 6필드 완성봉. — Rule 키 `confirm_peak_111`. 주의: 내부에서 `_BarsClient` 가짜 클라이언트 + `ChartAnalyzer`(Redis 캐시 사용 가능)를 거친다 → 검정 때 Redis 없이 도는지 확인 필요 · fail-open
- 손익비 메모: 가상 일지 잣대는 SL 5 / TP 15 = 3R (실주문 청산과 다름 — 같은 R:R 로 재검정 필요) · 실주문판: 분할: 평단 손절 ROI 10 vs TP1 5 → 첫 익절 0.5R, TP4 20 = 2R · **물타기형 분할 추가(2·3차)** 있음 — 3차까지 다 들면 최악 −31U(310U×10%)
