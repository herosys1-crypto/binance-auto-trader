# 심볼 관리 재진입 — 10 USDT 프로브 (managed_reentry · Fix 365)

> 목록 A(우리가 만든 로직) 전략 카드 · 2026-12-17 · 기획 [[STRATEGY_REBUILD_PLAN_2026-12-17]] 2절 양식 · 코드 기본값 기준(운영 DB 안 봄) · 코드에서 확인 못 한 숫자는 「미확인」

- 출처: 사장님 9/09 「첫 진입에 실패하면 청산하고 재진입 모니터링으로 특별 관리 … 다시 10usdt로 진입해서 성공하면 포지션추가로 … 10번까지 반복」
- 아이디어: 실패한 심볼을 명부에 올려 운영 진입 게이트가 한쪽만 신호일 때 10 USDT 로 반복 진입.
- 방향·판정 봉: LONG·SHORT · 15m·4h(게이트)
- 진입 수식: 명부 = 최근 48h 종료된 OBV 자동 인스턴스의 연속 실패 심볼(최대 20) · `stage_entry_signal.check_stage_entry_signal`(4H OBV 게이트 · 양방향 차단 · SHORT 장세 · 15m confirm_peak) 가 롱·숏 중 한쪽만 참 → 같은 템플릿 10 USDT 시장가 · 심볼 쿨다운 900초 · 하루 10 · 전용 슬롯 5 · 연속 실패 10회면 소진 · 신호 없이 7일이면 해제
- 손절 / 익절 / 기한: 같은 템플릿(손실이면 전량 청산 = probe 모드) · 이기면 템플릿 단계로 추가
- 지금 상태: `managed_symbol_entry_enabled` 기본 1 · 전역 halt=1 이면 주문 안 나감(LEGACY_JOBS 에는 없음 — managed_symbols 잡은 감춤 대상 아님, 확인)
- 기존 증거: 실매매 26건 30.8% **−211.19**(시스템 −18.41 · 사람 +257.26 · 모름 −450.05)(「자동매매 로직별 실적 2026-12-07」)
- 검정 함수: **ctx 어댑터 필요(BinanceClient 형태)**: `check_stage_entry_signal(bc, db, symbol, side)` 는 bc.get_klines 를 부른다 → `chart_learning._BarsClient` 같은 가짜 클라이언트로 과거 봉 주입 가능. 단 confirm_peak 는 데이터 부족 시 통과(fail-open)라 주의
- 손익비 메모: 1단계 10 USDT 고정 · 지면 같은 크기 반복(최대 10번) — 손익비는 템플릿 단계 구조 따름(미확인)
