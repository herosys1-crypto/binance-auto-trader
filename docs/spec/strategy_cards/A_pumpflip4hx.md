# 4H 완화 급등 정점 SHORT (4hx)

> 목록 A(우리가 만든 로직) 전략 카드 · 2026-12-17 · 기획 [[STRATEGY_REBUILD_PLAN_2026-12-17]] 2절 양식 · 코드 기본값 기준(운영 DB 안 봄) · 코드에서 확인 못 한 숫자는 「미확인」

- 출처: 사장님 12/07 「둘 다 그림자로 만들어줘」(Fix 514) · 12/08 「4H 완화 가족 실주문 경로 개발」(Fix 526) · 근거 `scripts/entry_condition_study/pump_add_study_2026_12_07.py`
- 아이디어: 1번 정점 신호 문턱을 낮춰(상승 ×1.5·RSI 75·밴드 폭 0.8) 진입을 두 배로.
- 방향·판정 봉: SHORT(실주문 기본) · LONG 은 그림자만 · 4h
- 진입 수식: `pump_flip.is_peak_signal` 과 같은 식에 Params 덮어쓰기 rise48=1.5 · rsi=75 · width=0.8 · long_max_dip=0.30 (`pump_flip_tf_worker.FAMS['4hx']`). SHORT 진입 조건(MACD 2봉 감소·앞선 급등 없음 등)은 A_pumpflip_now 와 같음. 감시 종목 = 4H 가족 무장 종목
- 손절 / 익절 / 기한: 그림자: 손절 min(정점×1.02, 진입×1.25) · 익절 진입×0.875 · 10일. 실주문: 2배 · 판정 손절 ROI · TP1 ROI 25 사다리 25%씩 · TP1 뒤 −5%p 추적 · 확장 없음 · `pumpflip4hx_sides` 기본 SHORT
- 지금 상태: 코드 기본 `pumpflip4hx_mode` = shadow · 증거금 0
- 기존 증거: 180일 그림자 청산 재생 진입 67 → 136 · 합계 +921 → +1,155(두 반기 +, Fix 514 주석) · **실주문 청산 재생**: 4hx 가 더하는 몫 SHORT 70번 +50.1(건당 +0.7, 앞 반기 +2.7) → 켜기 권고 안 함(「급등 정점 4hx 실주문 청산 재생 2026-12-08」)
- 검정 함수: 바로 쓸 수 있음: `pump_flip.on_4h_close(state, indicators(bars), Params.from_dict({'rise48':1.5,'rsi':75,'width':0.8,'long_max_dip':0.3}))`
- 손익비 메모: A_pumpflip_now 와 같음(손절폭 가변 vs 익절 12.5%, 실주문 사다리 TP1 25) · 확장 없음
