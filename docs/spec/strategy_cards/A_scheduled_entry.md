# 예약 진입 (사람이 만든 예약 전략)

> 목록 A(우리가 만든 로직) 전략 카드 · 2026-12-17 · 기획 [[STRATEGY_REBUILD_PLAN_2026-12-17]] 2절 양식 · 코드 기본값 기준(운영 DB 안 봄) · 코드에서 확인 못 한 숫자는 「미확인」

- 출처: 사장님 8/27 「예약 전략으로 만들면 시스템이 진입가능할때 예약해 놓은 전략으로 진행」(Fix 182)
- 아이디어: 사람이 만든 WAITING 예약 전략을 운영 진입 게이트가 통과할 때 1단계 진입.
- 방향·판정 봉: 사람 지정 · 15m·4h(게이트)
- 진입 수식: capital_management_mode=scheduled 인 WAITING 전략 · `check_stage_entry_signal`(4H OBV 게이트 ② 양방향 차단 ③ SHORT 장세 ④ 15m confirm_peak) 통과 · 진입 직전 슬롯·중복 재확인
- 손절 / 익절 / 기한: 사람 템플릿 그대로
- 지금 상태: `scheduled_entry_enabled` 기본 **0(끔)**
- 기존 증거: 미확인(사람 전략이라 자동 가족 집계 밖)
- 검정 함수: 게이트만 검정 가능 — A_managed_reentry 와 같은 `check_stage_entry_signal` + 가짜 클라이언트 어댑터. 전략 자체는 사람 몫이라 검정 대상 아님
- 손익비 메모: 사람 템플릿 따름
