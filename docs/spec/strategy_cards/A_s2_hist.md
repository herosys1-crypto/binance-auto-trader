# 반등 뒤 히스토 꺾임 SHORT (s2_hist_turn_down · rf_s2_short = 3A)

> 목록 A(우리가 만든 로직) 전략 카드 · 2026-12-17 · 기획 [[STRATEGY_REBUILD_PLAN_2026-12-17]] 2절 양식 · 코드 기본값 기준(운영 DB 안 봄) · 코드에서 확인 못 한 숫자는 「미확인」

- 출처: 우리 학습(차트 학습 일지 후보 규칙) · 대기열 3A(9/12 사장님 승인)
- 아이디어: MACD 히스토가 양수에서 2봉 연속 줄고 8봉 고점을 못 넘으면 SHORT.
- 방향·판정 봉: SHORT · 15m
- 진입 수식: j ≥ 8 · hist[j−1] > 0 · hist[j] < hist[j−1] < hist[j−2] · close[j] < max(high[j−8..j−1]) · 자리(rf) = UP24 또는 UP35_DOWN24
- 손절 / 익절 / 기한: 가상 측정 잣대: 일지 라벨(`chart_learning.sim`) = 레버 2 · SL −5% ROI · TP +15% ROI · 12h · 같은 봉 둘 다 닿으면 손절. 가상매매 live 엔진 = 단일 10U · TP 15/20/25/30 · 손절 −25 (`rule_families` 주석). rf_s2_short: 분할(entry 기본 split): 1·2·3차 증거금 10/100/200 · 심도 3/5/7% · 평단 ROI −10% 전량 손절 · TP1 ROI 5%(TP2~4 = 10/15/20) 25%씩 · TP1 뒤 고점 대비 3% 되돌림 잔량 청산 · 레버 2 · 기한 없음(엔진 기본, 별도 기한 코드 미확인) (단일일 때 손절 대안 swing8 = 직전 8봉 고점 +1%)
- 지금 상태: 가상 규칙 기록 중 · rf_s2_short 코드 기본 mode = shadow(10/16 운영에서 off 승인 — REVIEW_NOTES) · 규칙 가족 잡(`rule_families`)도 `LEGACY_JOBS` 에 있어 기본 감춤이면 실주문·그림자 기록 모두 안 돈다. 가상 규칙(`paper_trading` 워커)은 감춤 대상이 아니라 계속 기록된다.
- 기존 증거: 9/13 가상 v2 house Δ+0.54 4/4 · live Δ+1.38 4/4 · 9/15 분할 재생 기준선 대비 +0.2/+0.4(`rule_families` 주석) · **10/16 폐기**: 필터 안 순수익 −0.13% · 하루 1건 −(REVIEW_NOTES)
- 검정 함수: **ctx 어댑터 필요 — 이미 있음**: `app.services.paper_trading.Series.build(kl15, kl4h).ctx(j)` → `app.services.chart_learning.RULES` 중 해당 Rule 의 `fn(ctx)` (또는 `paper_trading.evaluate_rules(series, j)` 로 전체 규칙 한 번에). kl15·kl4h = 6필드 완성봉. — Rule 키 `s2_hist_turn_down`
- 손익비 메모: 가상 일지 잣대는 SL 5 / TP 15 = 3R (실주문 청산과 다름 — 같은 R:R 로 재검정 필요) · 실주문판: 분할: 평단 손절 ROI 10 vs TP1 5 → 첫 익절 0.5R, TP4 20 = 2R · **물타기형 분할 추가(2·3차)** 있음 — 3차까지 다 들면 최악 −31U(310U×10%)
