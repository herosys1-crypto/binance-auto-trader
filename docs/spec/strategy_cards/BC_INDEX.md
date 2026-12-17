# 전략 카드 색인 — B(사장님 첨부) · C(유튜브·외부) · N(전문팀 1차 후보)

> **[핵심 요약]** 카드 29장(B 17 · C 8 · N 4). `evaluate(bars, j, side, p, cache)` 그대로 import 가능한 것은 **3장**(볼밴 파동 · 3중 이평 · 정상 추세 눌림). 운영 판정 함수는 있지만 형태가 달라 얇은 어댑터가 필요한 것 13장. 수식 확정(검정 함수 새로 작성)이 필요한 것 12장. OpenRig 은 매매 전략이 아니라 성적표에서 뺀다.
> 상태는 **코드 기본값** 기준(운영 DB 안 봄). 숫자 출처는 카드마다 「출처 / 사장님 / Claude가 정함」으로 나눔.

목적: 기획서 `docs/spec/STRATEGY_REBUILD_PLAN_2026-12-17.md` 1단계(전략 카드) 중 목록 B·C + 5절 후보. A 목록(우리 자동 가족·가상 규칙)은 `A_*.md`(다른 작업자).
연결: Obsidian `판정·측정/전략 전면 재정리·재검정 기획 2026-12-17` · `판정·측정/전체 자료 종합 — 성공 로직 찾기 2026-12-17`

검정 함수 표시: ✅ = `evaluate(bars, j, side, p, cache)` 그대로 · 🔧 = 운영 함수 있음, 어댑터 필요 · ✏️ = 수식 확정 필요(연구 스크립트만 있거나 없음) · — = 해당 없음

| 카드 | 이름 | 출처 | 방향 | 봉 | 상태(코드 기본) | 검정 함수 | 필요한 자료 | 기존 증거 한 줄 |
|---|---|---|---|---|---|---|---|---|
| B_bb_ema_trend | 볼린저 EMA 추세 | 사장님 첨부 `bollinger_ema…md` · Fix 429 | 양방향 | 1d | 그림자(on 도 shadow) | 🔧 `bb_ema.trend_signal` | OHLC | 표본 부족 · 10/16 LONG 폐기 권고 · 10/25 SHORT 기각 |
| B_bb_ema_reversal | 볼린저 반전(리버절) | 같은 문서 전략 2 · Fix 429 | 양방향 | 1d | 그림자 | 🔧 `bb_ema.reversal_signal` | OHLC | rev_long n1,077 −4.60/건 · 역행 36% · rev_short 대비 −3.8 |
| B_bb_wave | 볼밴 중심선 파동 | 사장님 첨부(퓨처온TV) · Fix 431 | LONG(+거울) | 5m/15m | 그림자 | ✅ `bb_wave.evaluate` | OHLCV | SHORT 가상 + 이나 2년 무작위 대비 edge ≈ 0 · LONG −3.17 |
| B_triple_ma | 3중 이평 눌림 | 사장님 첨부(Malyarovich) · Fix 432 | 양방향 | 1h/15m | 그림자 | ✅ `triple_ma.evaluate` | OHLC | 2년 무작위 대비 −0.16 · LONG 폐기 권고 |
| B_ema_pullback | EMA 추세 눌림 | 사장님 YAML · Fix 423~425 | 양방향 | 1d | 그림자(진입 준비 알림 켬) | 🔧 `ema_pullback.signal` | OHLCV | 표본 부족 · 10/25 기각 · LONG 폐기 권고 |
| B_ichimoku_kijun | 일목 기준선 복합 | 사장님 `code_artifact (1).md` · Fix 465·467 | 양방향 | 1h/4h/1d | 가상 실험실 + 예약 인스턴스만 · 기준선 청산 shadow | 🔧 `bars_from`→`entry_at`→`simulate` (BTC 장세 함수 필요) | OHLCV + BTC | 출처 그대로 ±0.03R · 챔피언 1h SHORT +0.26R 하한 −0.16 |
| B_trend_pullback | 정상 추세 눌림 LONG | 사장님 그림 ① · Fix 475 | LONG | 1d | 그림자(on 도 shadow) | ✅ `trend_pullback.evaluate` | OHLC (대형 필터는 과거 시총 없음) | 전체 +0.03R · 시총 10억$↑ +0.22R(160) |
| B_bb_force_cci | 볼밴 & 세력 CCI | 사장님 `code_artifact.md` · Fix 380 | 양방향 | 15m/1h | 전략 A·B 연구만 · 방향 게이트 shadow | ✏️ (게이트 값만 `force_cci_gate.force_cci`) | OHLCV | 전략서 청산 12변형 전부 손실 · SHORT 스퀴즈 부품 +0.88/+0.68 |
| B_vsw_spike_wick_4h | 거래량 폭발 윗꼬리 SHORT 4H | 사장님 2Z 차트 · Fix 560 | SHORT | 4h(+1h 재생) | 그림자 | 🔧 `vsw.is_signal`+`replay` | OHLCV | 무작위 대비 두 기간 건당 +12.7 USDT |
| B_vsh_spike_wick_1h | 1H 거래량 폭발 ×30 | 사장님 12/16 · Fix 561 | SHORT | 1h | 그림자 | 🔧 `vsh.is_signal`+`replay` | OHLCV | 안 본 기간 2,676건 +16.6(대조 +3.3) · 40조합 중 선택 · 65% 4H 와 겹침 |
| B_bb_swing | 볼밴 스윙 | 사장님 9/14 verbatim | 양방향 | 15m+4h | 그림자 | 🔧 `bb_swing_rules.short_signal`·`long_signal` (분할 실행 재현 필요) | OHLC | SHORT 백테스트 전부 적자 · LONG 그림자 −0.95/건 |
| B_btw_flow_reclimb_long | BTW형 조정 뒤 재상승 LONG | 사장님 12/15 BTW 차트 | LONG | 1d+4h→1h | 기각(대체됨) | ✏️ (연구 `flow_swing_*`) | OHLCV | 발견 +2.78% → 안 본 2023~24 −5.11%(174) 기각 |
| B_btc_obv_macd_weak_floor_short | BTC OBV·MACD 약세 + 약한 바닥 SHORT | 사장님 12/15 OBV·MACD | SHORT | 1d+4h | 그림자 후보(구현 모듈 미확인) | ✏️ (연구 `obv_macd_*`) | OHLCV + BTC 일봉 | 852건 승 71% +9.60% · 무작위 대비 +1.38(구간 0 걸침) |
| B_doctrine_pump_top_split_short | [사상] 급등 정점 분할 SHORT | 사상 v3 ① · v2 · 7중 정점 | SHORT | 15m+4h | 사상 카드(구현 = A 가족) | ✏️ | OHLCV | 실매매 180일 플러스는 SHORT 정점 계열뿐 |
| B_doctrine_surge_pullback_long | [사상] 급등 중 조정 → 재급등 LONG | 사상 v3 ②⑥ · v2 3·4 | LONG | 4h+15m | 사상 카드 | ✏️ | OHLCV | 반대 증거 다수(Fix 377 뒤집힘 · 4년 자료 실패) |
| B_doctrine_dump_breakdown_short | [사상] 볼밴 지지 붕괴 지속 하락 SHORT | 사상 v3 ③ · v2 SHORT 3 | SHORT | 4h/1d+15m | 사상 카드 | ✏️ | OHLCV | 가상 s1_breakdown edge −0.08(장세 몫) |
| B_doctrine_bottom_rebound_long | [사상] 급락 반등·하단 지지 LONG | 사상 v2 1·2 | LONG | 15m/4h | 사상 카드 | ✏️ | OHLCV | 실매매 저점 LONG −1,387 · 가상 bottom_331 −1.16 |
| C_fujimoto_rsi_l1_s1 | 후지모토 1차 RSI | 후지모토 시게루 · Fix 368·427 | 양방향 | 1d(가상 1d·15m) | 그림자 | 🔧 `compute`→`fujimoto_stages[1]` | OHLC | l1 앞 +0.90 뒤 −5.22 · s1 −1.40 · on 금지 |
| C_fujimoto_div_l2_s2 | 후지모토 2차 다이버전스 | 같음 | 양방향 | 1d | 그림자 | 🔧 `fujimoto_stages[2]` | OHLC | l2 +0.57(뒤 −6.12) · S2 폐기 권고 |
| C_fujimoto_ichimoku_l3_s3 | 후지모토 3차 일목 | 같음 | 양방향 | 1d | 그림자 | 🔧 `fujimoto_stages[3]` | OHLC | L3(15분) 10/16 후보 · 11/11 edge +0.02 · s3 −0.94 |
| C_mach7_ma_trap | 마하세븐 속임수 돌파 | 마하세븐(한봉호) · Fix 368 | 양방향 | 1d | 그림자 | 🔧 `mach7_signal` | OHLC | 무작위보다 나쁨 edge −1.00(S)·−1.01(L) · on 금지 |
| C_candle_battle_v220 | 캔들 세력 공방 v2.20 | 유튜브 캔들 공방 · Fix 360 | 양방향 | 15m | 그림자 | 🔧 `candle_battle.reversal_signal` | OHLC | short edge +0.34(앞 −/뒤 +) · long edge −0.23 |
| C_ema_vcp_coolramagi | 쿨라매기 EMA+VCP | 유튜브 쿨라매기 · v137 | 양방향 | 4h+1h+15m | 분석 표시 전용 · confluence_gate 끔 | 🔧 `EMAVCPAnalyzer.analyze_*`+`combine` | OHLCV | 필터(4H·1H) 유효 · 방아쇠(15m) 두 자료 상반 |
| C_sar_ichimoku | SAR + 일목 구름 | 해외선물 매매법 · v138 | 양방향 | 4h+1h+15m | 분석 표시 전용 | 🔧 `SARIchimokuAnalyzer.analyze_*`+`combine` | OHLC | A등급 41건 적중 22% < B등급 43% |
| C_openrig_video | OpenRig 영상 | 유튜브 OpenRig | — | — | 매매 전략 아님 | — | — | 에이전트 팀 운영 강의 — 검정 대상 제외 |
| N_L1R | L1-R 하단 이탈 뒤 1H 돌파 LONG | 전문팀 12/17 · 기회 지도 L1 | LONG | 4h+1h | 후보(코드 없음) | ✏️ | OHLCV + 시장폭(전 종목 24h) | L1 10/10일 우세 · 가상 zone_l1 edge −0.60 |
| N_S4R | S4-R 하락 추세 반등 꼭대기 SHORT | 전문팀 12/17 · S4 | SHORT | 4h+1h | 후보(원판 rf_zone_s4 shadow) | ✏️ | OHLCV | S4 승 72% · 가상 zone_s4 edge −0.49 |
| N_SQZT | SQZ-T 압축 박스 돌파 | 전문팀 12/17 | 양방향 | 1h+4h | 후보 | ✏️ | OHLCV | 직접 측정 없음 · 스퀴즈 부품 방향 따라 부호 반대 |
| N_DEEPL | DEEP-L 깊은 조정 양봉 LONG | 전문팀 12/17 | LONG | 미정(1h 추정) | 후보 | ✏️ | OHLCV | Fix 377 같은 계열 뒤집힘 |

## 묶음 요약
- **✅ 바로 검정(evaluate 그대로)**: B_bb_wave · B_triple_ma · B_trend_pullback
- **🔧 어댑터만 쓰면 운영 판정과 같게 검정**: B_bb_ema_trend · B_bb_ema_reversal · B_ema_pullback · B_ichimoku_kijun · B_vsw_spike_wick_4h · B_vsh_spike_wick_1h · B_bb_swing · C_fujimoto ×3 · C_mach7_ma_trap · C_candle_battle_v220 · C_ema_vcp_coolramagi · C_sar_ichimoku
- **✏️ 수식 확정 필요**: B_bb_force_cci(전략 A·B) · B_btw_flow_reclimb_long · B_btc_obv_macd_weak_floor_short · 사상 카드 4장 · N 4장
- **OHLCV 만으로 완전 검정 불가**: B_trend_pullback 의 대형(시총) 필터 — 과거 시점 시총 없음(전체판은 가능) · N_L1R 시장폭 — 전 종목 24h 변동으로 재구성은 가능하나 운영 정의(거래대금 문턱·종목군)와 맞는지 미확인 · B_ichimoku_kijun / B_btc_obv_macd 는 BTC 시계열 필요(OHLCV 로 가능). 펀딩·OI·현물 자료가 필요한 카드는 없음.
- **물타기·분할(드문 큰 손실 구조)**: B_bb_swing(10/100/200) · 사상 카드(분할·2배 재진입) · 후지모토(1:2:7 추가) — 공통 구조 청산(물타기 없음)으로도 같이 잴 것.
