# 저점 LONG v226 (bottom_long)

> 목록 A(우리가 만든 로직) 전략 카드 · 2026-12-17 · 기획 [[STRATEGY_REBUILD_PLAN_2026-12-17]] 2절 양식 · 코드 기본값 기준(운영 DB 안 봄) · 코드에서 확인 못 한 숫자는 「미확인」

- 출처: 사장님 8/24 「v219와 같은 로직으로 롱을 만들어줘」 · 「OBV = 지속성! RSI/CCI/MACD = 단기 움직임!」 · Fix 48(OBV 하드 게이트) · Fix 244(급등 중 조정 1순위)
- 아이디어: 급락 종목에서 4H OBV 가 올라오고 15분 지표가 저점 회복이면 LONG.
- 방향·판정 봉: LONG · 15m(4H OBV 관문)
- 진입 수식: 감지 `long_bottom_detector_worker`: 하위 50 · 24h ≤ −10% · 15m 점수 ≥3/5 · 1h·4h 반대(SHORT) 점수 ≥3 이면 제외 · 신뢰도 ≥0.85. 진입 `auto_long_at_bottom_worker` 7조건 AND: ① 4H OBV 상승 지속(없으면 즉시 제외) ② 15m MACD 골든/히스토 반전 ③ RSI 30 근처 회복 ④ CCI −200 근처 회복 ⑤ 최근 3봉 거래량 증가 ⑥ BB 하단 지지·복귀 ⑦ 24h −5%~+10% — 각 수치 문턱 **미확인**. 「급등 중 조정」 갈래 `surge_pullback_long_enabled` 기본 1
- 손절 / 익절 / 기한: 손절·익절 = 템플릿·워커 기본(미확인) · 자본 `sajangnim_default_capital` 300(주석)
- 지금 상태: 코드 기본 스위치는 켬이지만 전역 `auto_trading_halt` 기본 1(중단) + 이 워커 잡이 `legacy_logic.LEGACY_JOBS` 에 있어 `legacy_logic_visible` 기본 0 이면 실행 안 함 → 사실상 **끔** · 스위치 `sajangnim_bottom_long_enabled` 기본 1
- 기존 증거: 실매매 199건 승률 14.1% **−1,386.95**(시스템 −392.41 · 모름 −994.54) — 자동 전체 손실의 대부분(「자동매매 로직별 실적 2026-12-07」)
- 검정 함수: **수식 확정 필요**(ChartAnalyzer·워커 내부 문턱). 비슷한 가상 규칙 = bottom_331(A_bottom331)
- 손익비 메모: 미확인 — 승률 14% 에 손실이었으니 평균 이익이 손실의 6배를 못 넘었다
