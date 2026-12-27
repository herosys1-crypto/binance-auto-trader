"""급등 정점 SHORT · 돌파 LONG — 실주문 경로 (Fix 501 · 2026-12-02 사장님 「12/15 판정 결과에 따른 개발을 지금 개발해둬」).

켜는 법(사장님만): `pumpflip_mode = on` + `pumpflip_margin_usdt`(진입 증거금) + `pumpflip_loss_breaker_usdt`(가족 손실 한도).
자동매매 전면 중단은 그대로 둔다 — 셋이 모두 있으면 이 가족만 「가족 단독 예외」로 통과(Fix 502 · auto_trading_halt.family_exempt).
셋 중 하나라도 없으면 실주문은 나가지 않고 그림자 기록만 한다(fail-closed).
인스턴스 설정 우선(사장님 12/02): 만들 때 기본값만 넣고, 그 뒤엔 인스턴스 화면에서 바꾼 익절·손절·추적 값으로 돈다 — 이 모듈은 다시 쓰지 않는다.

진입: 그림자 판정(services/pump_flip.py)이 낸 「open」 사건 그대로 — 그 4H 봉 마감 직후 시장가 1단계.
  · 템플릿 1단계 · 레버리지 2배 고정 · 증거금 = pumpflip_margin_usdt
  · 손절 = 인스턴스 강제 손절 칸(force_sl_roi_override) 에 이 전략이 검증한 값 = 손절 가격폭 × 2
  · 익절 = 인스턴스 기본 익절 사다리 그대로 (사장님 12/02 「전략인스턴스의 전략으로 해줘」) —
           사장님 수동 전략과 같은 템플릿(TP1~5 = 10/15/20/25/30 · 25%씩 · 그 뒤 자동 연장) + 인스턴스 TP1 = 25 (「+25%부터 수익을 실현」)
           → ROI +25% 부터 25%씩 나눠 정리 · 나머지는 엔진 추적 익절
  · 기한 없음 (사장님 12/02 「기간은 정하지 않아야 해」)
생성 관문은 공용 create_strategy_instance 가 그대로 건다: 자동매매 중단 · 가족 하루 최대(daily_max_pumpflip) ·
  차트 자리 게이트(이 가족 기본 off — 급등 종목은 정의상 그 게이트의 반대) · 손실 차단기 · 계정 동시 한도 · 킬스위치는 주문 단계.

🧪 Fix 526 (2026-12-08 사장님 「4H 완화 가족 실주문 경로 개발해주고 과거 데이타로 검증해서로직을 완성해줘」): 4H 완화(4hx) 가족도 같은 길.
  가족마다 LiveFam 한 줄(설정 키·표식·출처·종류). 4H 는 FAM_4H = 위 상수 그대로(동작 무변경).
  4hx 는 자기 칸(pumpflip4hx_mode · _margin_usdt · _loss_breaker_usdt · _max_concurrent · _sides) — 4H 칸과 섞지 않는다.
  두 가족이 같은 종목을 함께 들지 않는다(헤지 모드에서 같은 종목·방향은 거래소 포지션 하나 = 두 인스턴스가 한 포지션을 나눠 쥠).
  동시 상한은 가족마다 따로 센다. 근거 = scripts/entry_condition_study/pump_4hx_live_study_2026_12_08.py (실주문 익절 사다리 재생).

🎯 Fix 544 (2026-12-14 사장님 「지표 4개 합의 … 로직으로 만들어 운영할수 있게」 · 「Fix 544 개발 진행해줘」): 급등 정점 지표 합의(i4) 가족.
  판정 = Fix 543 그림자의 「지표 합의」 갈래 그대로(신호가 −3% + 1시간·4시간봉 RSI·MACD·OBV·CCI 네 개 모두 하락) · 주문 = workers/pump_flip_i4_live_worker.py
  익절 = TP1 한 번에 전량(가격 8% = ROI 16%) · 손절 = 가격 40%(ROI 80%) · 추적 없음 — 25%씩 나누는 다른 두 가족과 다르다.
  🪙 Fix 546 (2026-12-14 사장님 「1배속 기준으로 모두 변경해서」): i4 실주문은 **레버리지 1배** · 익절 가격 12.5% 전량 ·
     pumpflipi4_stop_enabled 1 = 손절 60%(그림자 s6 행) / 0 = 손절 없음(그림자 n1 행 — 강제청산 직전 +90% 에서만 닫음). 위 8%·40%·2배는 그림자 i4 갈래에만 남는다.
  🥇 Fix 547 (2026-12-14 사장님 「1번 개선안으로 개발하고 배포까지 진행해주고」): 1번(4H · FAM_4H)도 바로 들어가지 않고 **지표 8개(1h·4h RSI·MACD·OBV·CCI)가 모두
     약세가 되는 첫 순간**의 그림자 행(cfm4hg1)을 주문한다 — 1배 · 익절 가격 10% 전량 · 손절 60% · SHORT 만. 아래 25%씩 사다리·2배·LONG 은 이제 4hx 에만 남는다.
  📐 Fix 548 (2026-12-14 사장님 「1번 말씀하신 방식, 2배 … 과 3번 말씀하신 방식, 2배 … 이걸로 개발해서 자동매매를 진행해줘」): **1번·3번 실주문 = 2배 ·
     첫 익절 ROI 25% 부터 25%씩 사다리 · 손실 −58% 에서 첫 증거금의 절반만큼 포지션 확장 한 번(services/pump_flip_extend.py) · 손절 = 합친 증거금의 60%**.
     위 Fix 546·547 의 1배·전량 익절은 그 방식으로 이미 열린 인스턴스와 그림자에만 남는다. 주문 신호 = 그림자 행 cfm4hg2(1번)·cfm4hh2(3번).
  둘 다 켤 수 있다(사장님 「나는 둘다 켜야 하는데」): 3번 신호는 1번 신호에 거의 다 들어 있어 **같은 신호는 한 번만** 산다 — 1번이 먼저, 1번이 안 산(거절된) 신호만 3번이 산다.
     (같은 계좌·같은 종목 SHORT 은 거래소에서 포지션 하나로 합쳐져 두 인스턴스가 나눠 들 수 없다.)
  자동 멈춤 = 켠 뒤(또는 마지막으로 푼 뒤)부터의 누적 실현 손실이 pumpflipi4_loss_breaker_usdt 를 넘으면 새 진입 중단(7일 창 아님 — family_loss_breaker.CUMULATIVE).
  ⚡ Fix 565 (2026-12-16 사장님 「신호 즉시 진입 방식으로 되돌리는 개발 진행해줘 … 지금의 로직도 같이 운영해줘 먼저 진입하는 쪽으로」):
     1번에 「바로 진입」 갈래(FAM_4HN)를 되살린다 = 12/02~12/12 실주문(+677.8)과 같은 방식 — 1차 그림자 SHORT 행(mode=shadow, 4H 마감 진입) 그대로 ·
     2배 · TP1 ROI 25% 부터 25%씩 사다리 · 손절 = 판정 손절가(ROI = 가격폭 × 2) · 확장 없음 · SHORT 만(그때 실적 전부 SHORT · LONG 은 0건 — Claude가 정함).
     1번 설정(모드·증거금·손실 한도·동시 상한·하루 최대)을 지금 방식(cfm4hg2)과 같이 쓴다 = 「1번」 한 가족. 같은 신호는 먼저 조건이 맞은 쪽만 산다
     (바로 진입이 늘 먼저 — 바로 진입이 주문 없이 거절되면 지금 방식이 나중에 살 수 있다). 끄기 = pumpflip_now_enabled 0 (지금 방식만 남음).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Callable

logger = logging.getLogger(__name__)
FIX = "Fix501"
SIGNAL = "pumpflip"
ENTRY_ORIGIN = "auto_pumpflip"
STYPE = "pump_flip"
LEVERAGE = 2
S_MODE, S_MARGIN, S_MAXC, S_LOSS = "pumpflip_mode", "pumpflip_margin_usdt", "pumpflip_max_concurrent", "pumpflip_loss_breaker_usdt"
MAXC_DEFAULT = 3            # 사장님 12/02 「3번으로」 — 160일 재생 동시 보유 최대 2 · 3 이면 놓치는 진입 0 · 최악 동시 손실 ≈ 증거금 × 1.5
MARGIN_MAX = 15000.0        # 사장님 12/02 「최대 15000까지」 — 이보다 크면 거절(오타 방지)
TP_START_ROI = 25.0          # 사장님 「+25%부터 수익을 실현」 (인스턴스 TP1) · 설정 S_TP1 이 우선
TRAIL_RETRACE = 5.0          # 첫 익절 뒤 고점 ROI 대비 되돌림 청산 %p = 엔진 기본 5 그대로 · 설정 S_TRAIL 이 우선
# 12/09 사장님 「TP1 35 + 고점 대비 15%p 되돌림에 청산으로 만들어줘」 → 이어서 「기존상태로 … 개발을 해두고 차후에 진행여부를 정하자」:
#   기본은 지금 그대로(25·5). 35·15 로 바꾸려면 관제실에서 pumpflip_tp1_roi=35 · pumpflip_trailing_retrace_pct=15 (사장님 결정)
S_TP1, S_TRAIL = "pumpflip_tp1_roi", "pumpflip_trailing_retrace_pct"   # 사다리 익절 가족(1번·3번·4hx) · 새 인스턴스에만
TEMPLATE_TPS = (10, 15, 20, 25, 30)   # 사장님 수동 전략 템플릿과 같은 사다리 (TP1 이 25 로 옮겨지면 25/30/35/40/45 …)
MAX_DRIFT_PCT = 3.0         # Claude가 정함 — 주문 직전 가격이 판정 종가에서 이만큼 넘게 움직였으면 쫓지 않는다(손익 기준 유지)
S_CONFIRM = "pumpflip_confirm_mode"
# 📐 Fix 548 포지션 확장 — 사장님 12/14 「-58%정도에 … 500을 넣고」(진입 1,000 → 500 = 50%). 만들 때 인스턴스에 박아 두고 그 뒤엔 바꾸지 않는다.
S_EXT_ROI, S_EXT_MAX = "pumpflip_extend_roi", "pumpflip_extend_max_roi"          # 1번·3번 공용
EXT_PART, EXT_ROI = 50.0, 58.0
EXT_MAX_ROI = 70.0          # Claude가 정함 — 15초 사이에 급등해 손절선(−60%)을 건너뛰어도 여기까지는 확장이 먼저 · 이보다 크게는 못 정한다(합친 증거금 −60% 손절은 그대로라 최악 금액은 같다)
SIDES = ("SHORT", "LONG", "BOTH")


@dataclass(frozen=True)
class LiveFam:
    key: str              # auto_family_registry 가족 키 (= 손실 차단기 칸 <key>_loss_breaker_usdt · 하루 최대 daily_max_<key>)
    signal: str           # 인스턴스 entry_signal 표식
    origin: str           # entry_origin (String 20)
    stype: str            # strategy_type (registry 접두사로 가족을 가른다)
    name_prefix: str
    s_mode: str
    s_margin: str
    s_maxc: str
    s_loss: str
    s_sides: str | None   # None = 양방향 고정(설정 칸 없음)
    sides_default: str
    start_code: str
    fix: str
    full_tp: bool = False        # Fix 544: 판정이 준 익절가에서 TP1 전량(True) / 공용 사다리(False)
    sl_roi_max: float = 100.0    # 이보다 먼 손절은 거절 — 2배 강제청산(≈가격 +46~49%)보다 먼저 닫혀야 한다
    leverage: int = LEVERAGE
    sl_pct_max: float = 50.0     # 손절 가격폭 상한(미만) — 2배는 50, 1배는 강제청산(≈+95%) 앞까지
    s_extend: str | None = None  # 포지션 확장 크기(첫 증거금의 %) 칸 — 있으면 확장하는 가족(Fix 548)
    needs_rows: bool = False     # 확인 진입 그림자 행을 주문하는 가족(Fix 547) — 그림자가 꺼져 있으면 준비 안 됨
    s_enable: str | None = None  # Fix 565: 같은 가족 설정을 쓰는 갈래의 켬/끔 칸(없음·1 = 켬 · 0 = 끔)


FAM_4H = LiveFam("pumpflip", SIGNAL, ENTRY_ORIGIN, "pump_flipg2", "PUMPFLIP", S_MODE, S_MARGIN, S_MAXC, S_LOSS, None, "SHORT",
                 "PUMPFLIP_START_FAILED", "Fix548", sl_roi_max=80.0, needs_rows=True, s_extend="pumpflip_extend_part_pct")
#   stype = pump_flipg2 → 접두사 pump_flip 이라 가족(pumpflip)은 그대로 · 옛 방식(pump_flip · pump_flipg1=1배 전량 익절) 거래와 실적·전량 익절 예외를 구별한다
# 4hx SHORT 만 기본 — 실주문 사다리 재생(180일)에서 LONG 추가분 18번 +154 중 뒤 반기 +3.4(≈0) · SHORT 58번 +586 은 두 반기 모두 +. Claude가 정함.
FAM_4HX = LiveFam("pumpflip4hx", "pumpflip4hx", "auto_pumpflip4hx", "pump_flip4hx", "PUMPFLIP4HX", "pumpflip4hx_mode",
                  "pumpflip4hx_margin_usdt", "pumpflip4hx_max_concurrent", "pumpflip4hx_loss_breaker_usdt", "pumpflip4hx_sides",
                  "SHORT", "PUMPFLIP4HX_START_FAILED", "Fix526")
FAM_I4 = LiveFam("pumpflipi4", "pumpflipi4", "auto_pumpflipi4", "pump_flipi4x", "PUMPFLIPI4", "pumpflipi4_mode",
                 "pumpflipi4_margin_usdt", "pumpflipi4_max_concurrent", "pumpflipi4_loss_breaker_usdt", None,
                 "SHORT", "PUMPFLIPI4_START_FAILED", "Fix548", sl_roi_max=80.0, needs_rows=True, s_extend="pumpflipi4_extend_part_pct")
S_NOW = "pumpflip_now_enabled"
# ⚡ Fix 565 1번 바로 진입 — 가족 키·표식·출처·설정은 FAM_4H 와 같다(같은 「1번」) · 유형만 옛 바로 진입(pump_flip)으로 구별(실적·확장 없음)
FAM_4HN = LiveFam("pumpflip", SIGNAL, ENTRY_ORIGIN, STYPE, "PUMPFLIP", S_MODE, S_MARGIN, S_MAXC, S_LOSS, None, "SHORT",
                  "PUMPFLIP_START_FAILED", "Fix565", s_enable=S_NOW)
# ⏳ Fix 573 신호 뒤 7% 더 간 다음 진입 (services/pump_flip_wait.py) — 12/20 사장님 「롱신호가 나오고 -7%가 더 하락하면 포지션에 진입」 → 1번 LONG 갈래도 실주문
S_WAIT, S_WAIT_H, S_LONG = "pumpflip_wait_pct", "pumpflip_wait_hours", "pumpflip_long_enabled"
S_WAIT_SL_SHORT, S_WAIT_SL_LONG = "pumpflip_wait_sl_short_pct", "pumpflip_wait_sl_long_pct"
WAIT_PCT, WAIT_H, WAIT_SL = 7.0, 72.0, {S_WAIT_SL_SHORT: 25.0, S_WAIT_SL_LONG: 15.0}
FAM_4HL = replace(FAM_4HN, sides_default="LONG", fix="Fix573", s_enable=S_LONG)      # 바로 진입 갈래와 같은 모양(2배 · 사다리 · 확장 없음) · 방향만 LONG · 대기 진입에서만 쓴다
LIVE_FAMS: dict[str, LiveFam] = {f.key: f for f in (FAM_4H, FAM_4HX, FAM_I4)}      # 키당 하나 — FAM_4HN 은 FAM_4H 와 같은 키라 넣지 않는다(설정·출처가 같다)
LIVE_SIGNALS = frozenset(f.signal for f in LIVE_FAMS.values())
LIVE_ORIGINS = frozenset(f.origin for f in LIVE_FAMS.values())


OPEN_LOCK_KEY = "pumpflip:live_open_lock"   # Fix 526: 4H 워커(:01·:04·:08)와 4hx 워커(:06)가 겹쳐도 「보유 확인 → 생성」을 한 번에 하나만
OPEN_LOCK_TTL = 300                          # Claude가 정함 — 생성+1단계 시장가 한 번(수 초)보다 훨씬 넉넉히 (교차 감사: 90 은 짧다)
OPEN_LOCK_WAIT_S = 60.0                      # Claude가 정함 — 이만큼 기다려도 못 잡으면 이번 사건은 건너뜀(중복보다 놓침이 낫다) · 4H 놓침 줄이게 60
_UNLOCK_LUA = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end"


def with_open_lock(r, fn: Callable[[], tuple[bool, str]], *, wait_s: float = OPEN_LOCK_WAIT_S,
                   sleep: Callable[[float], Any] | None = None, clock: Callable[[], float] | None = None) -> tuple[bool, str]:
    """급등 정점 실주문 가족 공용 잠금 안에서 fn(=open_live) 실행. 잠금을 못 잡거나 Redis 오류면 주문하지 않는다(fail-closed)."""
    import time
    import uuid
    sleep = sleep or time.sleep
    clock = clock or time.monotonic
    token = uuid.uuid4().hex
    t0 = clock()
    try:
        while not r.set(OPEN_LOCK_KEY, token, nx=True, ex=OPEN_LOCK_TTL):
            if clock() - t0 >= wait_s:
                return False, "다른 급등 정점 가족이 주문 중 — 이번 사건은 건너뜀"
            sleep(0.5)
    except Exception as e:  # noqa: BLE001
        return False, f"주문 잠금 실패(Redis) — 주문 안 함: {type(e).__name__}"
    try:
        return fn()
    finally:
        try:
            if hasattr(r, "eval"):                                   # 토큰 비교+삭제를 한 번에(남의 잠금을 지우지 않게)
                r.eval(_UNLOCK_LUA, 1, OPEN_LOCK_KEY, token)
            else:
                cur = r.get(OPEN_LOCK_KEY)
                if (cur.decode() if isinstance(cur, bytes) else cur) == token:
                    r.delete(OPEN_LOCK_KEY)
        except Exception:  # noqa: BLE001 — TTL 이 푼다
            pass


# 🪙 Fix 550 (2026-12-15 사장님 「주식형 종목 빼도록 고쳐서」): 1번·3번은 코인 종목만.
#   주식형(TRADIFI) 종목은 주식 병합 때 가격이 8~10배로 뛰어 급등처럼 보인다 — SNXX 12/8 · CYPH 12/11 은 4시간봉 **안에서** 뛰어 Fix 532 봉 사이 틈 검사를 지나간다.
#   근거 재생(24개월)의 자료도 코인뿐이었다(주식형 0종목). 종목 종류 판정은 Fix 425 공용 함수를 쓴다.
def _coin_rows(db, symbols) -> dict[str, bool]:
    """종목 표에 있는 것만 {종목: 코인인가}. 실패는 부르는 쪽이 정한다."""
    from sqlalchemy import select
    from app.models.symbol import Symbol
    from app.services.ema_pullback import is_coin_row
    syms = sorted(set(symbols))
    return {s: is_coin_row(raw, ct) for s, raw, ct in db.execute(
        select(Symbol.symbol, Symbol.raw_exchange_info, Symbol.contract_type).where(Symbol.symbol.in_(syms))).all()} if syms else {}


def non_coin_symbols(db, symbols) -> set[str]:
    """감시에서 뺄 종목 = 표에 「코인 아님」으로 적힌 것만. 모르는 종목·조회 실패는 계속 감시한다(신호 기록이 멈추지 않게 — 주문은 confirmed_coin 가 막는다)."""
    try:
        return {s for s, coin in _coin_rows(db, symbols).items() if not coin}
    except Exception as e:  # noqa: BLE001
        db.rollback()                                                       # 판정만 실패 — 뒤의 기록이 같은 세션을 쓴다
        logger.warning("[Fix550] 종목 종류 조회 실패 → 이번 회차는 거르지 않음: %s", type(e).__name__)
        return set()


def confirmed_coin(db, symbol: str) -> tuple[bool, str]:
    """실주문 직전 — 코인이라고 확인된 것만 (모름·조회 실패 = 주문 안 함)."""
    try:
        coin = _coin_rows(db, [symbol]).get(symbol)
    except Exception as e:  # noqa: BLE001
        db.rollback()
        return False, f"종목 종류 확인 실패 — 주문 안 함: {type(e).__name__}"
    if coin is None:
        return False, "종목 표에 없음 — 코인인지 몰라 주문 안 함"
    return (True, "") if coin else (False, "코인 종목이 아님(주식형 등)")


def fam_by_origin(origin: Any) -> LiveFam | None:
    o = str(origin or "")
    return next((f for f in LIVE_FAMS.values() if f.origin == o), None)

# 관제실 칸 (auto_control 이 이 표를 그대로 읽는다) — 값 · 설명 · 출처
SETTINGS: dict[str, tuple[str, str, str]] = {
    "copy_solo_enabled": ("0", "1 = 켬 · 0 = 끔 — 주 계정이 증거금 부족으로 1번에 못 들어갈 때 서브계정만 진입 (Fix 594 · 「따라 하기」가 켜져 있어야 함)",
                       "사장님 12/26 「서브계정만 진입하는 기능 개발하고 시험해줘」 · 켜기는 사장님"),
    "copy_solo_loss_limit_usdt": ("0", "서브만 진입 — 서브계정마다 최근 7일 1번 실현 손실 한도 USDT. 0 = 1번 손실 한도 × 따라 하기 비율", "Claude가 정함"),
    S_MODE: ("shadow", "off | shadow(가상 기록만) | on(실주문 — 아래 증거금·손실 한도가 0 이면 안 나감 · 준비되면 자동매매 전면 중단 중에도 이 가족만 통과(Fix 502))",
             "사장님 12/01 「가상매매를 진행」 · 실주문 켜기는 사장님"),
    S_MARGIN: ("0", "진입 1번 증거금 USDT (레버리지 2배 · 최대 15,000). 0 = 실주문 안 함 · 확장까지 하고 지면 이 금액의 약 91%", "사장님이 정함 — 아직 0 (12/02 「처음이라 100으로」)"),
    S_LOSS: ("0", "이 가족 최근 7일 실현 손실 한도 USDT (손실 차단기). 0 = 실주문 안 함", "사장님이 정함 — 아직 0"),
    S_MAXC: (str(MAXC_DEFAULT), "동시에 들고 있는 실주문 종목 수 상한", "사장님 12/02 「3번으로」"),
    # 🧪 Fix 526 4H 완화(4hx) — 모드 칸은 그림자 감시(pump_flip_tf_worker)와 같은 칸: on + 증거금 + 손실 한도 = 실주문
    FAM_4HX.s_mode: ("shadow", "off | shadow(가상 기록만) | on(실주문 — 아래 증거금·손실 한도가 0 이면 그림자만 · 준비되면 전면 중단 중에도 이 가족만 통과)",
                     "사장님 12/07 「그림자로 만들어줘」 · 실주문 켜기는 사장님"),
    FAM_4HX.s_margin: ("0", "진입 1번 증거금 USDT (레버리지 2배 고정 · 최대 15,000). 0 = 실주문 안 함", "사장님이 정함 — 아직 0"),
    FAM_4HX.s_maxc: (str(MAXC_DEFAULT), "이 가족 동시 실주문 종목 수 상한 (4H 가족과 따로 센다)",
                     "Claude가 정함 — 4H 와 같은 3 · 180일 재생 동시 3 초과로 건너뛴 진입 8번"),
    FAM_4HX.s_sides: ("SHORT", "실주문 방향 SHORT | LONG | BOTH (그림자 기록은 늘 양방향)",
                      "Claude가 정함 — 재생에서 LONG 뒤 반기 ≈0 · 바꾸기는 사장님"),
    # 🎯 Fix 544 지표 합의(i4) — 그림자 기록은 Fix 543(pumpflip_confirm_mode)이 늘 따로 한다. 여기 칸은 실주문만.
    FAM_I4.s_mode: ("shadow", "off | shadow(실주문 안 함 · 가상 기록은 확인 진입 그림자가 계속) | on(실주문 — 아래 증거금·손실 한도가 있어야 함 · 1번도 켜져 있으면 1번이 안 산 신호만 산다)",
                    "사장님 12/14 「로직으로 만들어 운영할수 있게」 · 실주문 켜기는 사장님"),
    FAM_I4.s_margin: ("0", "진입 1번 증거금 USDT (레버리지 2배 · 최대 15,000). 0 = 실주문 안 함 · 확장까지 하고 지면 이 금액의 약 91%", "사장님이 정함 — 아직 0"),
    FAM_4H.s_extend: (f"{EXT_PART:g}", "1번 포지션 확장 크기 = 첫 증거금의 몇 % (1,000 이면 50 = 500) · 0 = 확장 안 함 — 새 진입부터", "사장님 12/14 「증거금 500을 넣고 … 전체포지션이 1500」"),
    FAM_I4.s_extend: (f"{EXT_PART:g}", "3번 포지션 확장 크기 = 첫 증거금의 몇 % (1,000 이면 50 = 500) · 0 = 확장 안 함 — 새 진입부터", "사장님 12/14 「증거금 500을 넣고 … 전체포지션이 1500」"),
    S_EXT_ROI: (f"{EXT_ROI:g}", "확장하는 손실 ROI% (1번·3번 공용 · 첫 익절 전에 한 번만) — 새 진입부터", "사장님 12/14 「-58%정도에」"),
    S_EXT_MAX: (f"{EXT_MAX_ROI:g}", "이 손실 ROI% 를 넘었으면 확장하지 않고 손절 (1번·3번 공용) — 급등으로 손절선을 건너뛰었을 때의 한계", "Claude가 정함"),
    FAM_I4.s_maxc: (str(MAXC_DEFAULT), "이 가족 동시 실주문 종목 수 상한", "Claude가 정함 — 24개월 재생 실제 최대 동시 3"),
    S_NOW: ("1", "1번 바로 진입 갈래 1 = 켬 · 0 = 끔 (1번 모드·증거금·손실 한도는 지금 방식과 같이 씀 · 같은 신호는 먼저 조건이 맞은 쪽만)",
            "사장님 12/16 「신호 즉시 진입 방식으로 되돌리는 … 지금의 로직도 같이 운영해줘 먼저 진입하는 쪽으로」"),
    S_WAIT: (f"{WAIT_PCT:g}", "신호가 난 뒤 실제 가격이 이만큼(%) 더 가야 진입 — SHORT 은 더 오르면 · LONG 은 더 내리면 (레버리지와 무관한 코인 가격 · 1번·3번 공용) · 0 = 옛 방식(신호 즉시 · SHORT 만)",
             "사장님 12/20 「숏신호가 나오고 +7%가 더 상승하면 … 롱신호가 나오고 -7%가 더 하락하면 포지션에 진입」"),
    S_WAIT_H: (f"{WAIT_H:g}", "신호 뒤 이 시간 안에 그 가격에 닿지 않으면 그 신호는 버린다 (시간)", "Claude가 정함"),
    S_LONG: ("1", "1번 돌파 LONG 실주문 1 = 켬 · 0 = 끔 (가격 대기 진입에서만)", "사장님 12/20 「롱신호가 나오고 -7%가 더 하락하면 포지션에 진입」"),
    S_WAIT_SL_SHORT: (f"{WAIT_SL[S_WAIT_SL_SHORT]:g}", "대기 진입 SHORT(바로 신호 갈래) 손절 — 실제 진입가에서 가격 % (지표 확인 갈래는 30% 그대로)", "Claude가 정함 — 원래 규칙의 최대폭"),
    S_WAIT_SL_LONG: (f"{WAIT_SL[S_WAIT_SL_LONG]:g}", "대기 진입 LONG 손절 — 실제 진입가에서 가격 %", "Claude가 정함 — 원래 LONG 규칙 그대로"),
    S_TP1: (f"{TP_START_ROI:g}", "첫 익절 시작 ROI%(TP1 · 이후 +5 사다리) — 1번·3번·4hx 새 인스턴스에만",
            "기본 25 = 지금 그대로 · 후보 35(사장님 12/09 「차후에 진행여부를 정하자」)"),
    S_TRAIL: (f"{TRAIL_RETRACE:g}", "첫 익절 뒤 고점 ROI 대비 이만큼(%p) 되돌리면 잔량 청산 — 1번·3번·4hx 새 인스턴스에만",
              "기본 5 = 엔진 기본 그대로 · 후보 15(사장님 12/09 「차후에 진행여부를 정하자」)"),
}


def _s(db, key: str) -> str | None:
    from app.services.system_settings_service import SystemSettingsService
    v = SystemSettingsService(db).get(key)
    return None if v is None else str(v).strip()


def _pos_num(raw: str | None, hi: float) -> float | None:
    try:
        v = float(raw) if raw not in (None, "") else None
    except (TypeError, ValueError):
        return None
    return v if v is not None and v == v and 0 < v <= hi else None


def sides_of(raw: str | None, default: str) -> str:
    v = str(raw or "").strip().upper()
    return v if v in SIDES else default


def live_params(db, fam: LiveFam = FAM_4H) -> dict:
    """실주문 준비 상태. ok=False 면 이유를 담는다 — 그림자 기록은 따로 계속된다."""
    mode = (_s(db, fam.s_mode) or "shadow").lower()
    margin = _pos_num(_s(db, fam.s_margin), MARGIN_MAX)
    loss = _pos_num(_s(db, fam.s_loss), 100000.0)
    maxc_raw = _pos_num(_s(db, fam.s_maxc), 20)
    p = {"mode": mode, "margin": margin, "loss_limit": loss, "max_concurrent": int(maxc_raw) if maxc_raw else MAXC_DEFAULT,
         "fam": fam.key, "sides": sides_of(_s(db, fam.s_sides), fam.sides_default) if fam.s_sides else fam.sides_default}
    if fam.s_extend:
        p["extend"] = extend_params(db, fam)
    why = []
    if mode != "on":
        why.append("모드 on 아님")
    if margin is None:
        why.append(f"{fam.s_margin} 없음")
    if loss is None:
        why.append(f"{fam.s_loss} 없음")
    if fam.needs_rows and (_s(db, S_CONFIRM) or "shadow").lower() in ("off", "0", "false"):
        why.append(f"확인 진입 그림자({S_CONFIRM})가 꺼져 있음 — 주문할 신호가 없다")
    if fam.s_enable and (_s(db, fam.s_enable) or "1").strip().lower() in ("0", "off", "false", "no"):
        why.append(f"{fam.s_enable} 0 — 이 갈래만 끔")
    p["ok"], p["why"] = not why, " · ".join(why)
    return p


def _rng(db, key, lo, hi, default):
    try:
        v = float(_s(db, key))
    except Exception:  # noqa: BLE001 — 없음·이상·조회 실패 = 기본값
        return default
    return v if v == v and lo <= v <= hi else default


def exit_params(db) -> tuple[float, float]:
    """(TP1 ROI%, 트레일 되돌림 %p) — 설정 키가 범위 안이면 그 값, 없음·이상하면 지금 그대로(25, 5)."""
    return _rng(db, S_TP1, 5.0, 300.0, TP_START_ROI), _rng(db, S_TRAIL, 1.0, 50.0, TRAIL_RETRACE)


def wait_params(db) -> dict:
    """⏳ Fix 573 {pct, hours}. 없음·이상·조회 실패 = 7% 대기(즉시 진입으로 새지 않게). pct 0 = 옛 즉시 진입."""
    return {"pct": _rng(db, S_WAIT, 0.0, 50.0, WAIT_PCT), "hours": _rng(db, S_WAIT_H, 1.0, 240.0, WAIT_H)}


def wait_sl_pct(db, key: str) -> float:
    return _rng(db, key, 3.0, 40.0, WAIT_SL[key])


def extend_params(db, fam: LiveFam) -> dict:
    """📐 Fix 548 확장 계획 {part 0~1, roi, max_roi} — 범위 밖이면 기본값(50% · −58% · −70%). part 0 = 확장 안 함."""
    roi = _rng(db, S_EXT_ROI, 5.0, EXT_MAX_ROI, EXT_ROI)
    return {"part": _rng(db, fam.s_extend, 0.0, 100.0, EXT_PART) / 100, "roi": roi, "max_roi": max(roi, _rng(db, S_EXT_MAX, 5.0, EXT_MAX_ROI, EXT_MAX_ROI))}


def order_numbers(ev: dict, fam: LiveFam = FAM_4H) -> dict:
    """판정 사건 → 엔진 숫자 (순수 함수). 손절·익절 ROI% = 가격폭% × 레버리지."""
    e, sl, tp = float(ev["price"]), float(ev["sl"]), float(ev["tp"])
    if not (e > 0 and sl > 0 and tp > 0):
        raise ValueError("가격이 0 이하")
    side = ev["side"]
    if side == "SHORT":
        sl_pct, tp_pct = (sl / e - 1) * 100, (1 - tp / e) * 100
    elif side == "LONG":
        sl_pct, tp_pct = (1 - sl / e) * 100, (tp / e - 1) * 100
    else:
        raise ValueError(f"방향 {side}")
    if not (0 < sl_pct < fam.sl_pct_max and 0 < tp_pct < 50):
        raise ValueError(f"손절 {sl_pct:.2f}% · 익절 {tp_pct:.2f}% 범위 밖")
    return {"side": side, "sl_roi": round(sl_pct * fam.leverage, 4), "tp_roi": round(tp_pct * fam.leverage, 4)}


def template_kwargs(symbol: str, side: str, margin: float, now: datetime, fam: LiveFam = FAM_4H) -> dict:
    """1단계 · 익절은 사장님 수동 전략과 같은 템플릿 사다리(TP1~5 = 10/15/20/25/30 · 25%씩 · TP6~ 자동 연장)."""
    D = lambda v: Decimal(str(v))      # noqa: E731
    kw: dict[str, Any] = {
        "name": f"{fam.name_prefix}_{symbol}_{side}_{now:%Y%m%d_%H%M%S_%f}", "strategy_type": fam.stype, "side": side,
        "leverage": fam.leverage, "total_capital": D(margin),
        "stages_config": {"capitals": [float(margin)], "trigger_percents": [None], "stages_count": 1},
        "stage1_capital": D(margin), "stop_loss_percent_of_capital": D(90), "is_active": True,
    }
    for n, v in enumerate(TEMPLATE_TPS, start=1):
        kw[f"tp{n}_percent"] = D(v)
    for n in range(1, 5):
        kw[f"tp{n}_qty_ratio"] = D(25)
    if fam.full_tp:                              # Fix 544: 첫 익절에서 전량 — tp_sl_orchestrator.FULL_TP_STYPES 가 이 100 을 그대로 쓴다
        kw["tp1_qty_ratio"] = D(100)
    return kw


def _mainnet_account_id(db) -> int | None:
    from sqlalchemy import select
    from app.models.exchange_account import ExchangeAccount
    from app.services.primary_account import primary_account_id  # Fix 529 주 계정 (실계정 여러 개여도 멈추지 않게)
    return primary_account_id(db)


def _active(db) -> list:
    """급등 정점 실주문 가족 전부(4H·4hx)의 보유 — 종목 중복은 가족을 가리지 않고 막고, 동시 상한은 open_live 가 가족별로 센다(Fix 526)."""
    from sqlalchemy import select
    from app.core.strategy_status import ACTIVE_LIKE
    from app.models.strategy_instance import StrategyInstance as SI
    return db.execute(select(SI).where(SI.entry_signal.in_((*LIVE_SIGNALS, "npl")), (SI.status.in_(tuple(ACTIVE_LIKE)) | ((SI.status == "WAITING") & SI.is_archived.is_(False))))).scalars().all()   # Fix 508: 결과 불명으로 남은 WAITING 도 보유로 센다(중복 진입 방지) · Fix 510: 주석에 먹혔던 .scalars().all() 복구


def _tag(db, si, tags: dict) -> bool:
    for attempt in (1, 2):
        try:
            if attempt == 2:
                db.rollback()
                db.refresh(si)
            for k, v in tags.items():
                setattr(si, k, v)
            db.commit()
            return True
        except Exception as e:  # noqa: BLE001
            logger.error("[%s] #%s 표식 저장 실패(%d번째): %s", FIX, getattr(si, "id", "?"), attempt, e)
    try:
        db.rollback()
    except Exception:  # noqa: BLE001
        pass
    return False


def _stop_untagged(db, si) -> None:
    """표식 없는 인스턴스가 기본 손절·익절(−25% · TP 사다리)로 돌지 않게 1단계 전에 멈춘다."""
    try:
        db.rollback()
        db.refresh(si)
        if not si.current_position_qty:
            si.status = "STOPPED"
            si.last_error_message = f"[{FIX}] 표식 저장 실패 — 1단계 전에 멈춤"
            db.commit()
            logger.critical("[%s] #%s 표식 실패 → 멈춤", FIX, si.id)
        else:
            logger.critical("[%s] #%s 표식 실패 · ⚠️ 포지션 있음 — 사람 확인 필요", FIX, si.id)
    except Exception as e:  # noqa: BLE001
        logger.critical("[%s] #%s 표식 실패 뒤 멈춤도 실패 — 사람 확인 필요: %s", FIX, getattr(si, "id", "?"), e)


def open_live(db, symbol: str, ev: dict, p: dict, *, svc_factory: Callable[[Any], Any] | None = None,
              active_fn: Callable[[Any], list] | None = None, now: datetime | None = None,
              price_now: float | None = None, exec_factory: Callable[[Any, int], Any] | None = None,
              fam: LiveFam = FAM_4H) -> tuple[bool, str]:
    """그림자 「open」 사건 하나를 실주문 인스턴스로. 반환 (만들었나, 이유). 예외를 밖으로 던지지 않는다.
    price_now = 주문 직전 현재가(없으면 진입 안 함) — 판정 종가에서 MAX_DRIFT_PCT 넘게 움직였으면 쫓지 않는다(교차 감사)."""
    if not p.get("ok"):
        return False, p.get("why") or "준비 안 됨"
    if p.get("fam", FAM_4H.key) != fam.key:      # 표식 없는 설정 = 옛 4H 호출만 허용 (4hx 는 자기 live_params 결과여야 함 — 교차 감사)
        return False, f"설정 가족 불일치 {p.get('fam')}≠{fam.key}"
    sides = p.get("sides") or fam.sides_default
    if sides != "BOTH" and ev.get("side") != sides:
        return False, f"{ev.get('side')} 는 실주문 방향({sides}) 아님 — 그림자만"
    now = now or datetime.now(timezone.utc)
    try:
        nums = order_numbers(ev, fam)
    except (KeyError, TypeError, ValueError) as e:
        return False, f"숫자 오류: {e}"
    if nums["sl_roi"] > fam.sl_roi_max + 1e-6:
        return False, f"손절 ROI {nums['sl_roi']:g} 가 한도 {fam.sl_roi_max:g} 초과 — 강제청산에 너무 가까움"
    try:
        drift = abs(float(price_now) / float(ev["price"]) - 1) * 100
    except (TypeError, ValueError, ZeroDivisionError):
        return False, "현재가 없음"
    if not drift == drift or drift > MAX_DRIFT_PCT:
        return False, f"가격이 판정 종가에서 {drift:.1f}% 움직임 — 쫓지 않음"
    active = (active_fn or _active)(db)
    if any(str(getattr(si, "symbol", "")) == symbol for si in active):
        return False, "이미 보유"
    # 👥 Fix 593: 종목 수로 센다 — 서브계정 복제 행까지 따로 세어 한 종목이 3/3 을 채우던 결함(HOME #4712~4714). 복제만 남은 종목도 1개
    mine = {str(getattr(si, "symbol", "")) for si in active if (getattr(si, "entry_signal", None) or fam.signal) == fam.signal}
    if len(mine) >= int(p["max_concurrent"]):
        return False, f"동시 상한 {len(mine)}/{p['max_concurrent']}"
    if svc_factory is None:
        from app.services.strategy_service import StrategyService
        svc_factory = StrategyService
    from app.models.strategy_template import StrategyTemplate
    from app.services import copy_solo as SOLO
    from app.services.strategy_service import MarginShortError

    def create(**extra):
        tpl = StrategyTemplate(**template_kwargs(symbol, nums["side"], p["margin"], now, fam))
        db.add(tpl)
        db.flush()
        return svc_factory(db).create_strategy_instance(
            user_id=1, exchange_account_id=acc_id, strategy_template_id=tpl.id, symbol=symbol, side=nums["side"],
            start_price=Decimal(str(ev["price"])), leverage_override=fam.leverage, entry_origin=fam.origin, **extra)
    try:
        acc_id = _mainnet_account_id(db)
        if acc_id is None:
            db.rollback()
            return False, "실계정 없음"
        try:
            si = create()
        except MarginShortError:
            # 👥 Fix 597 (2026-12-27 DIAUSDT): 가용 잔액이 증거금의 절반도 안 되면 생성에서 먼저 거절돼 서브만 진입(Fix 594)까지 못 갔다.
            #   그 기능이 켜진 1번만 잔액 검사 없이 부모 행을 만든다. 주 계정 주문은 아예 시도하지 않고(아래 no_main) 「증거금 부족으로 멈춤」으로 닫아 spawn_solo 로 잇는다.
            if fam.key != SOLO.FAM_KEY or not SOLO.mode_on(db):
                raise
            db.rollback()
            si = create(margin_checked_at_entry=True)

            def no_main(_db, _acc):
                from app.services.execution_service import PreflightCheckFailed
                raise PreflightCheckFailed("전략 생성 때 주 계정 가용 잔액 부족 — 주 계정 주문은 시도하지 않음")
            exec_factory = no_main
    except ValueError as e:
        db.rollback()
        from app.services.auto_family_registry import is_limit_error
        return False, ("생성 관문: " if is_limit_error(e) else "생성 거절: ") + str(e)[:160]
    except Exception as e:  # noqa: BLE001
        db.rollback()
        return False, f"생성 오류: {e}"
    tp1_roi, trail = (nums["tp_roi"], TRAIL_RETRACE) if fam.full_tp else exit_params(db)
    tags = {"force_sl_enabled_override": True, "force_sl_roi_override": Decimal(str(nums["sl_roi"])),
            "tp1_pct_override": Decimal(str(tp1_roi)), "trailing_retrace_pct": Decimal(str(trail)), "entry_signal": fam.signal,
            "entry_signal_meta": {"fix": fam.fix, "fam": fam.key, "side": nums["side"], "entry_ref": float(ev["price"]), "sl": float(ev["sl"]),
                                  "tp": float(ev["tp"]), "sig_t": ev.get("sig_t"), "entry_t": ev.get("t"), "opened_at": now.isoformat(),
                                  **({"wait": ev["wait"]} if ev.get("wait") else {})}}      # ⏳ Fix 573 대기 폭·기준가
    if fam.s_extend:
        from app.services.pump_flip_extend import meta_for
        ext = meta_for(p.get("extend"))
        if ext:
            tags["entry_signal_meta"]["ext"] = ext
    if not _tag(db, si, tags):
        _stop_untagged(db, si)
        return False, "표식 실패 → 멈춤"
    # 🚀 Fix 508: 만들기만 하면 WAITING 에 멈춘다(#4665) — 표식(전면 중단 예외·손절) 뒤 바로 1단계 시장가 시작
    from app.services.auto_entry_start import start_or_stop
    res, why = start_or_stop(db, si, acc_id, code=fam.start_code, exec_factory=exec_factory)
    if res == "stopped":
        from app.services.copy_solo import spawn_solo        # 👥 Fix 594: 주 계정 증거금 부족일 때만 서브계정이 따로 진입 (copy_solo_enabled · 기본 꺼짐)
        entered, text = spawn_solo(db, si, fam_key=fam.key, res=res, why=why, family_limit=p.get("loss_limit"))
        if entered:
            return True, text
        return False, f"#{si.id} 1단계 시작 실패 → 주문 없이 멈춤: {why}" + (f" · {text}" if text else "")
    logger.warning("[%s] 🧪→💰 실주문 #%s %s %s 증거금 %s · 손절 ROI %s · 익절 = 인스턴스 사다리 TP1 %s%s", fam.fix, si.id, symbol,
                   nums["side"], p["margin"], nums["sl_roi"], f"{tp1_roi:g}{' 전량' if fam.full_tp else ''} · 되돌림 {trail:g}%p", "" if res == "started" else f" · 🚨 확인 필요: {why}")
    return True, f"#{si.id}" + ("" if res == "started" else f" (🚨 1단계 주문 확인 필요: {why})")
