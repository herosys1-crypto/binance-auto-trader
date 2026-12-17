# 기회 지도 S4 급반등 꼭대기 SHORT (zone_s4_spike_top_short · rf_zone_s4)

> 목록 A(우리가 만든 로직) 전략 카드 · 2026-12-17 · 기획 [[STRATEGY_REBUILD_PLAN_2026-12-17]] 2절 양식 · 코드 기본값 기준(운영 DB 안 봄) · 코드에서 확인 못 한 숫자는 「미확인」

- 출처: 사장님 9/19 「들어가면 이익은 극대화되는 구간을 찾아줘」 → 기회 지도 83,927 자리(Fix 379) · 9/20 「S4만 실매매로 … 지금 켜기까지」(Fix 387)
- 아이디어: 하락 추세(일봉 하단권) 속 짧은 급반등 꼭대기 + 1H 변동성 큼이면 SHORT.
- 방향·판정 봉: SHORT · 1h 마감(15m 봉으로 판정) + 일봉
- 진입 수식: 1시간 마감 봉에서만 · (15분봉 16개 저점 대비 종가 > +8% **또는** 1시간봉 16개 저점 대비 > +12%) · 1H ATR14 > 2.5% · 일봉 볼밴 위치 LOWER_HALF 또는 BELOW_LOWER (사전등록 숫자 — 바꾸면 규칙 키를 새로)
- 손절 / 익절 / 기한: rf_zone_s4: 단일: 증거금 10 · 레버 2 · 손절 ROI −25 · TP 15/20/25/30 ROI 각 25% · TP1 뒤 최고 ROI 대비 3%p 되돌림 잔량 청산(Fix 489) · 기한 없음 · 차트 게이트 기본 shadow · 동시 2
- 지금 상태: 가상 규칙 기록 중 · rf_zone_s4 코드 기본 mode = shadow (볼트: 10/21 자동매매 중단 때 그림자) · 규칙 가족 잡(`rule_families`)도 `LEGACY_JOBS` 에 있어 기본 감춤이면 실주문·그림자 기록 모두 안 돈다. 가상 규칙(`paper_trading` 워커)은 감춤 대상이 아니라 계속 기록된다.
- 기존 증거: 기회 지도 ROI 발견 +5.00 / 검증 +2.49 · 승률 72% · 손절률 15%(`opportunity_zones` 주석, `docs/learning/OPPORTUNITY_ZONES_2026-09-19.md`) · 10/16 필터 안 +2.75 · 앞 +5.28 / 뒤 +1.67 · 하루 1건 +3.28(KST)/+0.69(UTC) — 유일한 「유지」 · 두 줄 필터 −0.00(뒤 −1.00) → +3.22(뒤 +2.49) · 「S4 청산 방식 비교 2026-10-17」 지금 청산이 최선 · 실매매 39건 48.7% −52.83(사람 추가 −48.59)
- 검정 함수: **ctx 어댑터 필요 — 이미 있음**: `app.services.paper_trading.Series.build(kl15, kl4h).ctx(j)` → `app.services.chart_learning.RULES` 중 해당 Rule 의 `fn(ctx)` (또는 `paper_trading.evaluate_rules(series, j)` 로 전체 규칙 한 번에). kl15·kl4h = 6필드 완성봉. — Rule 키 `zone_s4_spike_top_short`. **주의**: `Series.ctx(j)` 의 kl1d 는 Series.k1d 전체를 넘긴다 → 검정 때 j 시각까지 닫힌 일봉으로 잘라 넣어야 미래 참조가 없다
- 손익비 메모: 단일: 손절 ROI 25 vs TP1 15(0.6R)~TP4 30(1.2R), 사다리 다 맞으면 평균 22.5 ≈ 0.9R · 추가·물타기 없음
