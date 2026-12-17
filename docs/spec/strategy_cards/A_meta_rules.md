# 규칙의 규칙 — 합의 LONG · 급등 정점 SHORT 30/중간 (consensus_long · pumptop_short_30/mid)

> 목록 A(우리가 만든 로직) 전략 카드 · 2026-12-17 · 기획 [[STRATEGY_REBUILD_PLAN_2026-12-17]] 2절 양식 · 코드 기본값 기준(운영 DB 안 봄) · 코드에서 확인 못 한 숫자는 「미확인」

- 출처: 사장님 10/10~11 「진행해줘」 (Fix 437 합의 LONG · Fix 438 급등 정점 SHORT) · 근거 「큰 수익 후보 — 합의 LONG 2026-10-10」 · 「SHORT 수익 자리 2026-10-11」
- 아이디어: 같은 15분봉에 다른 규칙이 여럿 켜졌는지 + 장세(시장폭·24h 등락)로 다시 고른다.
- 방향·판정 봉: 합의 = LONG · 급등 정점 = SHORT · 15m
- 진입 수식: 합의 LONG: 같은 봉에 켜진 LONG 규칙 수(기준선·자신 제외) ≥ 4 AND 시장폭(24h 상승 종목 비율) < 0.4. pumptop_short_30: SHORT 규칙 ≥1 켜짐 AND 24h ≥ +30%. pumptop_short_mid: SHORT 규칙 ≥1 AND 24h ≥ +10% AND 0.4 ≤ 시장폭 ≤ 0.6
- 손절 / 익절 / 기한: rf_consensus_long · rf_pumptop30 · rf_pumptop_mid: 단일: 증거금 10 · 레버 2 · 손절 ROI −25 · TP 15/20/25/30 ROI 각 25% · TP1 뒤 최고 ROI 대비 3%p 되돌림 잔량 청산(Fix 489) · 기한 없음 · 차트 게이트 shadow
- 지금 상태: 가상 판정 기록 중(consensus_enabled·pumptop_enabled 기본 1) · rf 3가족 코드 기본 shadow(10/16 운영 off) · 규칙 가족 잡(`rule_families`)도 `LEGACY_JOBS` 에 있어 기본 감춤이면 실주문·그림자 기록 모두 안 돈다. 가상 규칙(`paper_trading` 워커)은 감춤 대상이 아니라 계속 기록된다.
- 기존 증거: 합의 LONG 가상 30일 +3.68% · 무작위 대비 +2.99 · 앞 +6.48 / 뒤 +1.98 → **10/16 폐기** 순수익 −9.08%(268건) · 「consensus_long 대조 2026-11-21」 같은 시장폭 칸 무작위보다 −0.51. 급등 정점 30: 1,419건 +1.76% 무작위 대비 +4.13 → **10/16 폐기** 무작위보다 −4.0%p · 중간: −5.3%p(REVIEW_NOTES) · 비슷한 「24h +30% 무작위 SHORT」 가설 O30 통과·12/23 추가 확인(「가설 O 전진 판정 2026-12-09」)
- 검정 함수: **fired 어댑터 필요**: `paper_trading.evaluate_rules(series, j)` 로 다른 규칙 결과를 만든 뒤 `consensus_long.qualifies(fired, rule_side, breadth)` · `pump_top_short.judge(fired, rule_side, chg_24h, breadth)` — 시장폭(그 시각 전 종목 24h 상승 비율)·24h 등락 계산이 추가로 필요
- 손익비 메모: 단일: 손절 ROI 25 vs TP1 15(0.6R)~TP4 30(1.2R), 사다리 다 맞으면 평균 22.5 ≈ 0.9R · 추가·물타기 없음
