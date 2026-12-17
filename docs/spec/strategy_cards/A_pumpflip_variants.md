# 1번 파생 그림자 — 1h·1d 봉 · 오른 뒤 진입(g4·h4)

> 목록 A(우리가 만든 로직) 전략 카드 · 2026-12-17 · 기획 [[STRATEGY_REBUILD_PLAN_2026-12-17]] 2절 양식 · 코드 기본값 기준(운영 DB 안 봄) · 코드에서 확인 못 한 숫자는 「미확인」

- 출처: Fix 509(1h·1d 그림자) · 사장님 12/15 「진입한 뒤 잠깐 더 오르고 나서 떨어지는 경우가 많습니다 … 진입하는걸로」(Fix 555)
- 아이디어: 같은 정점 판정을 다른 봉 길이로, 또는 진입 자리보다 3% 오른 곳 지정가 SHORT.
- 방향·판정 봉: SHORT(·LONG) · 1h / 1d / 1h 지정가
- 진입 수식: 1h 가족: Params rise48=1.5 · long_max_dip=0.30 · short_min_drop=0.12 (진입가가 감시 중 최고가 아래 12% 미만이면 SHORT 안 함) · 감시 = 24h 무장 종목. 1d 가족: long_max_dip=0 · long_max_brk=0.08 · 전 종목. g4·h4: 1번(g2)·3번(h2) 진입 자리가 난 뒤 그 가격 × 1.03 지정가 SHORT(`find_rise`) · 72h 안에 안 닿으면 미진입
- 손절 / 익절 / 기한: 1h·1d: pump_flip 그림자 청산(손절 min(정점×1.02, 진입×1.25) · 익절 12.5% · 봉 수 기준 10일=봉 길이에 따라 다름 — 미확인). g4·h4: 2배 · 확장 없음 · 손절 가격 +30%(ROI −60) · TP1 ROI 25 사다리 · 체결 봉에서는 손절만 봄
- 지금 상태: 그림자만(`pumpflip1h_mode`·`pumpflip1d_mode` 코드 기본 shadow · live 연결이 없어 on 이어도 그림자) · g4·h4 = `pumpflip_confirm_mode` 기본 shadow
- 기존 증거: g4·h4: 안 본 자료 1번 31건 74.2% +987(바로 진입 +472) · 3번 31건 +971(+339) · 쓴 자료는 바로 진입과 비슷 · 30건이라 우연 범위 안(`pump_flip_confirm` 주석, `pump_rise_entry_study_2026_12_15.py`). 1h·1d 성적: 미확인
- 검정 함수: 바로 쓸 수 있음: 1h·1d = `pump_flip.on_4h_close(..., tf_ms=봉 길이)` · g4·h4 = `pump_flip_confirm.find_rise(base_ts, base_px, rows, 0.03, 72)` → `replay(..., fill_bar=True)`
- 손익비 메모: g4·h4: TP1 ROI 25 vs 손절 ROI 60 → 첫 익절 ≈0.42R · 확장 없음
