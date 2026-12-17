# 전략 카드 목록 A — 우리가 만든 로직 (색인)

> **[핵심 요약]** 자동매매 가족(`auto_control.LINE_ORDER`)과 가상 규칙(`chart_learning.RULES` · 기회 지도 · 합의/급등 정점)을 카드 35장으로 정리했다(2026-12-17).
> 검정 함수: 그대로 import 가능 10장 · ctx 어댑터 13장 + fired 어댑터 1장(어댑터 `paper_trading.Series.ctx` 가 이미 있음) · 가짜 클라이언트(게이트) 2장 · 순위 어댑터 1장 · 수식 확정 필요 8장.
> 기존 증거로 보면 실매매 플러스는 SHORT 정점 계열(top_short +338 · 1번 +678)뿐이고, 가상 규칙 대부분은 10/16 검토에서 「시장 방향 몫」으로 폐기·그림자다.
> 상태는 **코드 기본값** 기준(운영 DB 안 봄). 전역 `auto_trading_halt` 기본 1 · `legacy_logic_visible` 기본 0 이라 옛 워커·규칙 가족 잡은 기본으로 돌지 않는다.

연결: [[STRATEGY_REBUILD_PLAN_2026-12-17]] 1절 A · 2절 양식 · 볼트 `판정·측정/전체 자료 종합 — 성공 로직 찾기 2026-12-17` · `자동매매 로직별 실적 2026-12-07` · `전 전략 검토 2026-10-16`

범례 — 검정: **바로** = 순수 함수 import(봉 배열·상태기계) · **ctx** = `paper_trading.Series.build(kl15, kl4h).ctx(j)` 로 `RuleCtx` 만들어 `fn(ctx)` · **fired** = 다른 규칙 결과·시장폭 필요 · **BC** = 가짜 BinanceClient(`chart_learning._BarsClient` 방식) 필요 · **확정 필요** = 순수 판정 함수 없음

| # | 카드 | 이름 | 방향 | 봉 | 상태(코드 기본) | 검정 | 기존 증거 한 줄 |
|---|---|---|---|---|---|---|---|
| 1 | [[A_pumpflip_now]] | 1번 급등 정점 SHORT 바로 진입 | S | 4h | 그림자(증거금 0) · 운영 on(D-219) | 바로 | 실주문 바로 진입 14건 +678 · 확장 끔 안 본 시기 13건 − |
| 2 | [[A_pumpflip_g2]] | 1번 지표 8개 확인 + 확장 | S | 1h(4H 신호) | 그림자 | 바로 | 쓴 24개월 117건 88.9% +14,916 · 안 본 자료 36건 72% −1,906 |
| 3 | [[A_pumpflipi4]] | 3번 −3% + 지표 합의 | S | 1h(4H 신호) | 그림자 | 바로 | 쓴 자료 100건 87% +10,304 · 안 본 자료 35건 71% −2,039 |
| 4 | [[A_pumpflip4hx]] | 4H 완화 정점 SHORT | S | 4h | 그림자 | 바로 | 실주문 청산 재생 추가 몫 70번 +50(≈0) |
| 5 | [[A_pumpflip_breakout_long]] | 정점 뒤 7일 고점 돌파 LONG | L | 4h | 그림자만 | 바로 | 4hx LONG 18번 +154 · 뒤 반기 +3 |
| 6 | [[A_pumpflip_variants]] | 1h·1d 파생 · 오른 뒤 진입 g4·h4 | S(L) | 1h/1d | 그림자만 | 바로 | g4 안 본 31건 +987 vs 바로 +472(30건 · 우연 범위) |
| 7 | [[A_top_short]] | 급등 정점 SHORT v219/v223 | S | 15m(+1h·4h) | 끔(감춤·halt) | 확정 필요 | 실매매 384건 27.9% +338.4 · 8월 +527 → 9월 −188 |
| 8 | [[A_bottom_long]] | 저점 LONG v226 | L | 15m(+4H OBV) | 끔 | 확정 필요 | 실매매 199건 14.1% −1,386.95 (자동 손실 대부분) |
| 9 | [[A_surge_ladder]] | 급등 사다리 SHORT | S | 15m | 끔(off) | 부분(순위 어댑터) | 75건/12일 C안 건당 +12.67 · 최악 −250 |
| 10 | [[A_pump_split]] | 볼밴 분할(극값 꺾임) | L·S | 15m | 끔(0) | 바로 | 백테스트 건당 +1.80 · 실매매 75건 −56.00 |
| 11 | [[A_bb_swing]] | 볼밴 스윙 | L·S | 15m(+4h) | 그림자(감춤) | 바로 | LONG 미채택 · SHORT 보류 |
| 12 | [[A_bb_mid_line]] | 볼밴 중단선 | S(L 끔) | 15m | 그림자(감춤) | 바로(15m) | 백테스트 +785 · 실매매 83건 −21.32 |
| 13 | [[A_bb_break]] | BB 이탈 SUSTAINED · OBV 보류 · HC 속행 | L·S | 4h | 끔 | 확정 필요 | 실매매 43건 −169.18 · HC 3건 −44.18 |
| 14 | [[A_rt_reentry]] | 손절 뒤 재진입(1.5배) · 라스트 찬스 | L·S | 15m | 끔(감춤·halt) | 확정 필요 | 실매매 32건 15.6% −106.81 |
| 15 | [[A_success_pyramid]] | 익절 중 추가·익절 뒤 재진입 | 기존 방향 | 15m | 끔(halt) · 스위치 기본 켬 | 확정 필요 | 9건 0% −78.69 · 9/13 추가분 −91·−134 |
| 16 | [[A_managed_reentry]] | 심볼 관리 재진입 10U 프로브 | L·S | 15m·4h | halt 로 막힘 | BC(게이트) | 실매매 26건 30.8% −211.19 |
| 17 | [[A_ladder_restart]] | 사다리 재시작(사람 전략) | 원 방향 | 15m·4h | halt 로 막힘 | 확정 필요 | 미확인(원 가족으로 집계) |
| 18 | [[A_stage2_reversal]] | 저항 반전 · 전고점 돌파 반전(2단계) | S | 15m | 끔(감춤) | 확정 필요(오버레이) | 미확인 |
| 19 | [[A_scheduled_entry]] | 예약 진입(사람 예약) | 사람 | 15m·4h | 끔(0) | BC(게이트만) | 미확인 |
| 20 | [[A_unified_15m]] | 통합 15분 진입 | S/L | 15m | 끔(감춤·halt) | 확정 필요 | 실매매 7건 +72.37(표본 부족) |
| 21 | [[A_pds]] | 세력 펌프·덤프 SHORT 마틴게일 | S | 1d | 그림자 | 바로 | 백테스트 A +22,771(87% 가 2025~) · 그림자 37건 보류 |
| 22 | [[A_toprev]] | 정점 반전 (toprev_331 · rf_toprev) | S | 15m | 가상 기록 · rf 그림자 | ctx | 학습 상한 ≈59% · 10/16 시장 방향 몫 |
| 23 | [[A_s2_hist]] | 히스토 꺾임 3A | S | 15m | 가상 · rf 그림자(운영 off) | ctx | 10/16 폐기 −0.13% |
| 24 | [[A_s1_breakdown]] | 20봉 신저점 이탈 | S | 15m | 가상 · rf 그림자(운영 off) | ctx | 10/16 폐기 −0.36% |
| 25 | [[A_confirm_peak]] | 실매매 정점 확인 | S | 15m | 가상 · rf 그림자(운영 off) | ctx(+Redis 주의) | 첫 발동 −0.32 · 10/16 폐기 −0.19% |
| 26 | [[A_off8]] | 정점 대비 −8% | S | 15m | 가상 · rf 그림자 | ctx | UTC/KST 경계로 판정 뒤집힘 |
| 27 | [[A_pullback]] | 상승 중 조정 | L | 15m(+4h) | 가상 · rf 그림자 | ctx | 앞 + → 뒤 − (시장 방향) |
| 28 | [[A_bottom331]] | 저점 반전 3B | L | 15m | 가상 · rf 그림자 | ctx | 두 줄 필터 +3.17 · 10/16 뒤 −0.95% → 그림자 |
| 29 | [[A_surge_start]] | 상승 초입 3D | L | 15m | 가상 · rf 그림자(운영 off) | ctx | 10/16 폐기(무작위보다 나쁨) |
| 30 | [[A_multiday]] | 다일 반등(RSI<35 뒤 상승) | L | 15m | 가상 · rf 그림자 | ctx | 시장폭 낮음에서만 + |
| 31 | [[A_l1_hist]] | 히스토 상승 전환 | L | 15m | 가상 · rf 그림자 | ctx | 뒤 절반 − (시장 방향) |
| 32 | [[A_wick_rev]] | 꼬리 반전 L/S (v2.20 규칙화) | L·S | 15m | 가상 · rf 그림자 | ctx(또는 바로) | SHORT +0.44(기준 −0.65) · 실매매 LONG 4건 −79 |
| 33 | [[A_zone_s4]] | 기회 지도 S4 급반등 꼭대기 | S | 1h+1d | 가상 · rf 그림자 | ctx(일봉 자르기 주의) | 10/16 유일 「유지」 +2.75 · 실매매 39건 −52.83 |
| 34 | [[A_zone_l1]] | 기회 지도 L1 반등 초입 | L | 1h+4h | 가상만 | ctx | 검증 +4.48 → 10/16 폐기 권고 |
| 35 | [[A_meta_rules]] | 합의 LONG · 급등 정점 SHORT 30/중간 | L / S | 15m | 가상 · rf 그림자(운영 off) | fired | 합의 −9.08% · 급등30 무작위 −4.0%p → 폐기 |

## 카드로 만들지 않은 줄 (판정 로직 없음 · 다른 목록)
- `chart_pattern` · `auto_other` · `sajangnim_top`(옛 종류 — [[A_top_short]] 에 포함) · `human_template_auto`([[A_ladder_restart]] 에 포함) · `rt_lastchance`([[A_rt_reentry]]) · `obv_hold`·`pending_hc`·`auto_obv_enabled`([[A_bb_break]]) — `auto_control._GATE_ONLY_FAMILIES` 는 차트 게이트·하루 최대 칸만 있는 분류용 가족.
- `int` — 기획서 1절 A 표에 이름만 있고 코드(`auto_control`·`auto_family_registry`·워커 모드 키)에서 같은 가족을 찾지 못함 → **미확인**.
- 외부 가족(fujimoto·mach7·emapb·bbema·bbwave·trima·trpb) · `vsw`·`vsh` · `btc_weak_short`(Fix 552) · `xds`(Fix 557·558, 사장님 첨부 기획서) — 목록 B·C 작업자 몫.
- 감지 전용 워커(`DETECTORS`: long_bottom_detector · pump_top_detector 등)는 주문이 없어 해당 진입 카드(A_top_short·A_bottom_long) 안에 적음.

## 검정 틀에 넘길 때 주의 (코드 확인)
- 규칙 가족 실주문 청산(분할 10/100/200 · TP1 5 · 손절 −10 / 단일 TP 15~30 · 손절 −25)과 가상 일지 잣대(SL 5 · TP 15 · 12h)가 다르다 — 하나의 R 단위 청산으로 다시 재야 비교된다.
- `confirm_peak` 는 데이터 부족이면 통과(fail-open) · 내부 `ChartAnalyzer` 가 Redis 캐시를 쓸 수 있음.
- `Series.ctx(j)` 의 `kl1d` 는 자르지 않은 전체 일봉 → S4 검정 때 j 시각까지로 잘라야 함.
- 1번·3번 성적은 반드시 안 본 자료(2023~24 + 상장폐지)를 따로 보고(메모리 unseen-data-check-548).
