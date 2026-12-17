# 정점 반전 SHORT (toprev_331 · rf_toprev)

> 목록 A(우리가 만든 로직) 전략 카드 · 2026-12-17 · 기획 [[STRATEGY_REBUILD_PLAN_2026-12-17]] 2절 양식 · 코드 기본값 기준(운영 DB 안 봄) · 코드에서 확인 못 한 숫자는 「미확인」

- 출처: 우리 학습 9/03 캔들 100종목 국면 6종 `chart_events.is_top_reversal` (사장님 「최고점의 차트와 보조지표로 알 수 있잖아. 첫 진입은 그렇게 하고」) · 규칙 가족 9/15 등록
- 아이디어: 15분 20봉 신고가 직후 음봉 꺾임 + 조용한 고점 다지기 점수 2점 이상이면 SHORT.
- 방향·판정 봉: SHORT · 15m(4h·1h 점수 참고)
- 진입 수식: [필수] 최근 4봉 중 20봉 신고가가 있고 현재 봉은 신고가 아님 · 현재 봉 음봉 · 종가 < 직전 종가. [+1] 정점봉까지 24봉 상승폭(high[pk]−최저)/최저 ≤ 3% · [+1] 4H MACD 히스토 상승 중 · [+1] 4H OBV 정규화 기울기(14) ≤ −0.15 · [+1] 고점 터치 ≥2 AND 1H 히스토 안 오름 → **2점 이상**(Thresholds 기본)
- 손절 / 익절 / 기한: 가상 측정 잣대: 일지 라벨(`chart_learning.sim`) = 레버 2 · SL −5% ROI · TP +15% ROI · 12h · 같은 봉 둘 다 닿으면 손절. 가상매매 live 엔진 = 단일 10U · TP 15/20/25/30 · 손절 −25 (`rule_families` 주석). 규칙 가족 rf_toprev: 분할(entry 기본 split): 1·2·3차 증거금 10/100/200 · 심도 3/5/7% · 평단 ROI −10% 전량 손절 · TP1 ROI 5%(TP2~4 = 10/15/20) 25%씩 · TP1 뒤 고점 대비 3% 되돌림 잔량 청산 · 레버 2 · 기한 없음(엔진 기본, 별도 기한 코드 미확인)
- 지금 상태: 가상 규칙 = 기록 중 · rf_toprev 코드 기본 mode = shadow · 규칙 가족 잡(`rule_families`)도 `LEGACY_JOBS` 에 있어 기본 감춤이면 실주문·그림자 기록 모두 안 돈다. 가상 규칙(`paper_trading` 워커)은 감춤 대상이 아니라 계속 기록된다.
- 기존 증거: 학습: TOPREV_S1_STRICT_RUN n=114 74.6% · 4H hist+run24 n=234 64.5% · 「상한은 기준선 +5pp(≈59%)」(`chart_events` 주석) · 10/16 검토: SHORT 정점 반전은 앞 마이너스 → 뒤 플러스 = 시장 방향(「전 전략 검토 2026-10-16」)
- 검정 함수: **ctx 어댑터 필요 — 이미 있음**: `app.services.paper_trading.Series.build(kl15, kl4h).ctx(j)` → `app.services.chart_learning.RULES` 중 해당 Rule 의 `fn(ctx)` (또는 `paper_trading.evaluate_rules(series, j)` 로 전체 규칙 한 번에). kl15·kl4h = 6필드 완성봉. — Rule 키 `toprev_331` (내부 `chart_events.is_top_reversal(kl15, kl4h, kl_1h=, trim=False)` 도 직접 호출 가능)
- 손익비 메모: 가상 일지 잣대는 SL 5 / TP 15 = 3R (실주문 청산과 다름 — 같은 R:R 로 재검정 필요) · 실주문판: 분할: 평단 손절 ROI 10 vs TP1 5 → 첫 익절 0.5R, TP4 20 = 2R · **물타기형 분할 추가(2·3차)** 있음 — 3차까지 다 들면 최악 −31U(310U×10%)
