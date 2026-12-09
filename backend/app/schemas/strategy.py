from datetime import datetime
from decimal import Decimal
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field

StrategySide = Literal["LONG", "SHORT"]

class StagePlanPreview(BaseModel):
    stage_no: int
    trigger_mode: str
    trigger_percent: Decimal | None = None
    trigger_price: Decimal | None = None
    planned_capital: Decimal
    planned_qty: Decimal | None = None
    # 2026-05-11 (사용자 요청): 단계별 추가 증거금 (USDT). 미리보기 테이블 노출용.
    # None/0 = 추가 안 함. StagePlan dataclass.__dict__ 에서 그대로 전달.
    additional_margin_usdt: Decimal | None = None

class StrategyCalculateRequest(BaseModel):
    symbol: str = Field(..., min_length=1, max_length=30)
    side: StrategySide
    start_price: Decimal = Field(..., gt=0)
    strategy_template_id: int

class StrategyCalculateResponse(BaseModel):
    symbol: str
    side: StrategySide
    leverage: int
    stages: list[StagePlanPreview]
    tp1_percent: Decimal
    tp2_percent: Decimal
    tp3_percent: Decimal
    stop_loss_amount: Decimal

class StrategyCreateRequest(BaseModel):
    exchange_account_id: int
    strategy_template_id: int
    symbol: str
    side: StrategySide
    start_price: Decimal = Field(..., gt=0)
    # UX #18 (2026-04-29): 사용자가 템플릿 기본 레버리지를 override 할 수 있게 지원.
    # None 이면 템플릿 leverage 사용. 1~125 범위.
    leverage_override: int | None = Field(default=None, ge=1, le=125)
    # 🌟 v131 신 옵션 (2026-08-09 사장님!): 청산 후 재진입 트리거 + 단계별 개별!
    # Backend 실 로직 완성 (Phase 2-B)!
    retry_after_liquidation_enabled: bool | None = Field(default=False)
    retry_trigger_pct: Decimal | None = Field(default=Decimal("10"), ge=0, le=100)
    capital_management_mode: str | None = Field(default="fixed")  # "fixed" (사장님 사고!)
    # 🌟 v131 단계별 개별 트리거 (사장님 하이브리드!):
    # 예: {"3": 15, "4": 20} → 3단계 = 15% override, 4단계 = 20% override
    #     {} or null → 모든 단계 = retry_trigger_pct 기본값!
    retry_stage_trigger_pcts: dict[str, Decimal | None] | None = Field(default=None)
    # 🔀 Fix 369 (2026-09-13 사장님 — "기존방식 과 OBV 자동 둘을 완전 다르게 분리"): S3(화면/API 분리).
    # 화면(두 「+ 새 전략」 버튼)이 명시적으로 보낸다 — 어떤 모달에서 왔는지 서버가 검증할 수 있게.
    # None = 구 프론트/외부 호출자 호환(서버가 경고 로그만 남기고 허용, fail-open — 종목 진입 자체를
    # 막는 판정이 아니라 표시/검증용이라 여기서 막으면 기존 통합 흐름이 깨진다).
    # 값이 있으면 반드시 템플릿의 trigger_mode 와 일치해야 함 (불일치 = 400).
    family: Literal["legacy_manual", "obv_auto"] | None = Field(default=None)
    # 🗾 Fix 466 (2026-10-18 사장님): 예약 전략 진입 신호 — None = 기존 · "ichikijun" = 일목 실험실 챔피언 · "ichikijun:<변형 키>" = 변형 고정.
    #   예약(capital_management_mode="scheduled")일 때만 허용, 허용값 밖 = 400 (crud 에서 검증).
    entry_signal: str | None = Field(default=None, max_length=32)

class StrategyStopRequest(BaseModel):
    mode: Literal["cancel_only", "close_position_market", "emergency_stop"]
    reason: str | None = None

class StrategyActionResponse(BaseModel):
    strategy_id: int
    status: str
    message: str

class StrategyInstanceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    symbol: str
    side: StrategySide
    status: str
    reentry_ready: bool

class StrategyDetailResponse(StrategyInstanceResponse):
    leverage: int
    current_stage: int
    # 2026-06-05 fix (사장님 진단 박스 발견):
    # frontend strategies-list.js 의 Binance 비교 인라인 행 (PR #39) 이
    # s.exchange_account_id 필드 사용 → activeAccountIds 추출 → /binance-positions fetch.
    # 그러나 이 schema 에 필드 누락 → frontend = undefined → fetch skip → Binance 비교 행 표시 안 됨.
    # DB column 은 존재 (StrategyInstance.exchange_account_id), schema 만 노출 빠뜨림.
    exchange_account_id: int | None = None
    start_price: Decimal | None = None      # 운영자가 입력한 1단계 LIMIT 진입요청가
    avg_entry_price: Decimal | None = None
    current_position_qty: Decimal
    invested_capital: Decimal
    total_capital: Decimal | None = None    # 템플릿의 총 자본 (모든 단계 합계) — 마진 계산용
    realized_pnl: Decimal
    unrealized_pnl: Decimal
    liquidation_price: Decimal | None = None
    # ─── 크라이시스 복구 모드 + PnL 추적 (Phase D) ───
    max_loss_pct: Decimal | None = None
    max_profit_pct: Decimal | None = None
    crisis_mode_triggered_at: datetime | None = None
    crisis_first_tp_done_at: datetime | None = None
    peak_pnl_pct_after_first_tp: Decimal | None = None
    # ─── 사장님 trailing retrace 옵션 (alembic 0017, 2026-06-08) ───
    # peak 대비 -X% 회귀 시 전량 청산 (TRAILING_TP).
    # NULL/5 = default, 10/15/20 = 사장님 선택. 운영 중 실시간 변경.
    trailing_retrace_pct: Decimal | None = None
    # ─── 사장님 TP1 임계 옵션 (alembic 0018, 2026-06-08) ───
    # 정상 모드 = 사장님 옵션 (10/15/20/25) 적용
    # Crisis 모드 = 옵션 무시 = 옛 CRISIS_OVERRIDE 그대로 (TP1=5)
    # NULL = template default. 운영 중 PATCH 실시간 변경.
    tp1_pct_override: Decimal | None = None
    # ─── 손실 한도 강제 청산 전략별 override (alembic 0020, 2026-06-24) ───
    # NULL = 전역 설정 상속. enabled True/False + roi 5/10/15/20 = 전략 우선.
    # spec: FORCE_SL_LOSS_LIMIT_SPEC_2026-06-24.md
    force_sl_enabled_override: bool | None = None
    force_sl_roi_override: Decimal | None = None
    # 🎯 Fix 367c: 가족 표식 ('legacy_manual' = 기존 방식 처음 방식 / None)
    entry_profile: str | None = None
    entry_signal: str | None = None   # 🗾 Fix 466 예약 진입 신호 (배지용)
    # 🔀 Fix 369 (2026-09-13): 단일 진실 판정 — app.services.strategy_family.family_of() 의 결과.
    # 'legacy_manual' / 'obv_auto' / 'split' / 'single' / 'ladder' / 'other' / 'unknown'.
    # entry_profile 은 창구(사람이 만든 두 모달)만 구분하고, family 는 SPLIT/사다리/단일진입까지
    # 포함한 전체 판정이라 화면 배지·자동 채움은 이걸 우선 사용해야 한다 (crud.py 가 채움).
    family: str | None = None
    # 🗓 2026-09-15 사장님 「포지션에 들어가면 구분할수있게 확실하게」: 자동 전략 가족(app.services.auto_family_registry).
    #   사람이 만든 전략 = None. auto_label = 화면 배지 이름 (예: "볼밴 스윙", "3A 반등 뒤 hist 꺾임 SHORT").
    auto_family: str | None = None
    auto_label: str | None = None
    # 👥 다계정 3b·4단계 (Fix 535·536): 서브계정 복제 자식이면 부모 전략 id (화면 「👥 복제」 배지)
    copy_parent_id: int | None = None
    # 🔀 Fix 369 리뷰 (2026-09-13, HIGH #2 부수 항목): 관리 재진입 프로브가 복제한 템플릿
    # (managed_symbols.py template_for_side, 이름 `_quick_m<timestamp>_<SIDE>`)은 trigger_mode=
    # OBV_REVERSE 를 그대로 물려받아 family_of() 만으로는 「OBV 모달이 직접 만든 전략」과 구분이
    # 안 된다. 화면의 "OBV 모달 새 전략 자동 채움"이 이 복제본을 후보에서 빼려면 이름이 필요하다.
    template_name: str | None = None
    # ─── 진입 일시 (대시보드 표시용) ───
    created_at: datetime | None = None       # strategy 생성 시점
    # 2026-05-21 STOPPING 갇힘 감지용 — frontend 가 updated_at 기준 5분 초과 시
    # 「⚠️ 갇힘 N분」 배지 + 상단 경고 표시. 다른 status 에서도 단순 표시용으로 사용.
    updated_at: datetime | None = None       # 마지막 status/필드 변경 시점
    # ─── UI 진행도 표시 분모 (동적) ───
    # template 의 활성 단계 수 (stages_config.capitals 의 NOT NULL/0 카운트, 1~10)
    # template 의 활성 TP 수 (tp1~5_percent 의 NOT NULL 카운트, 1~5)
    # default 4 로 두면 backward-compat (이전 frontend 도 동작)
    total_active_stages: int = 4
    total_active_tps: int = 4
    # ─── 🧾 Fix 341 (2026-09-04): 「사다리」와 「피라미딩」을 화면에서 가른다 ───
    # 사장님: "이런 표기가 이상하잖아 완전 엉망이 되었네" (#2116: 진입 1/3 인데 702/1500)
    #   「1/3」은 사다리 단계, 「702」는 피라미딩 포함 총 증거금 — 서로 다른 축인데
    #   나란히 있어 "1단계 100인데 왜 702?" 로 읽힌다. 게다가 피라미딩이 total_capital
    #   만 올려(1200→1500) 사다리 합(900)과 어긋난다.
    #   → 세 값을 따로 준다. 계산 불가면 **None** (0 으로 채우면 그게 거짓 표시다).
    ladder_capital: Decimal | None = None          # 단계 계획 합계 (사다리로 계획된 자본)
    ladder_stage_count: int | None = None          # 단계 계획 개수
    pyramid_capital: Decimal | None = None         # total_capital − ladder_capital (추가진입으로 더해진 자본)
    invested_capital_computed: Decimal | None = None   # 체결 기준 실제 증거금 (Fix 333-b: 수량×평단÷레버)
    # 🌟 2026-08-06 v130 신 필드: template의 trigger_mode (구/OBV 구분!)
    # 'PRICE_DOWN_PCT' (기존) or 'OBV_REVERSE' (신)
    trigger_mode: str = "PRICE_DOWN_PCT"
    # 🤖 v175 (2026-08-18 사장님!): template의 strategy_type
    # 'manual' (기존), 'auto_bb_break' (v174 BB 자동 진입!), 'obv_reentry' etc.
    # UI에서 = 🤖 자동 진입 배지 판단!
    strategy_type: str = "manual"
    # ─── 실제 TP 발동 카운트 + 종료 사유 (UI 정확 표시용, 2026-05-03 fix) ───
    # tp_triggered_count: notifications 의 [TPN 익절 체결] 카운트 (TRAILING 제외)
    # last_close_reason: TP_FINAL / TRAILING / SL / MANUAL / NONE
    tp_triggered_count: int = 0
    last_close_reason: str = "NONE"
    # 2026-06-03 신규 (사장님 SL 한도 시각화): template 의 stop_loss_percent_of_capital.
    # frontend 「전략 인스턴스」 카드에 SL 한도 (total_capital × sl_pct / 100) 표시용.
    # 사장님 사상 (PR #57): SL = 투자금 대비 손실 % (레버리지 무관) → SL 한도 USDT 즉시 계산 가능.
    stop_loss_percent_of_capital: Decimal | None = None
    # ─── Soft delete (2026-05-06 PR #7 + C-full) ───
    # is_archived=true 면 default UI list 에서 숨김. ?include_archived=true 로 조회 시 표시 +
    # 「↻ 복원」 버튼 노출. archived_at 은 archive 시점 (audit log).
    is_archived: bool = False
    archived_at: datetime | None = None
    # 🌟 v131 (2026-08-09 사장님!): 청산 후 재진입 옵션 = UI 배지 표시!
    # 사장님 지적: "구분을 할수 있게 해줘"
    retry_after_liquidation_enabled: bool = False
    retry_trigger_pct: Decimal | None = None
    # 📅 Fix 182b (2026-08-27): 목록에서 「예정(예약)」을 구별하려면 이 값이 필요하다.
    #   WAITING 에는 「곧 시작 누를 것」과 「예약」이 섞이는데, 구별자가
    #   capital_management_mode == "scheduled" 다. 응답에 없으면 화면이 알 수 없다.
    capital_management_mode: str = "fixed"
