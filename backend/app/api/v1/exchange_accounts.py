"""Exchange Account 등록 / 조회 API.

운영자가 Swagger UI 또는 프론트엔드에서 거래소(Binance) API 키를 등록할 수 있는 엔드포인트.
api_key / api_secret 은 Fernet 으로 암호화되어 DB 에 저장된다.
삭제(DELETE)는 보안 사고 시 Kill-switch (`/admin/kill-switch/{id}/enable`) 로 대체.
"""
import logging
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user_id, get_db
from app.core.crypto import encrypt_text, decrypt_text
from app.integrations.binance.client import BinanceClient
from app.models.exchange_account import ExchangeAccount

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/exchange-accounts", tags=["exchange-accounts"])


# ═══════════════════════════════════════════════════════════════════════════
# 🚨 2026-09-03 (IP밴·부하 적대적 검증): 이 파일의 생짜 `requests.get` 3곳은
#    Fix 116 회로 차단기를 안 탄다
#
# 서명 호출 3곳이 `BinanceClient._request` 를 거치지 않고 HMAC 을 손으로 만들어
# `requests.get` 을 직접 부른다 (positionRisk 2곳 + openOrders 1곳).
# 그래서 다음이 **전부 우회**된다:
#   · Fix 116 IP ban 전역 회로 차단기   · Fix 124 weight 거버너   · Fix 118 계측
#
# 2026-08-26 사고의 핵심은 「**ban 중에 보낸 요청이 ban 을 연장한다**」였다.
# 신설 선물거래 터미널(/static/perp-terminal.html)처럼 상시 열어 두는 화면이
# 이 경로들을 초 단위로 폴링하면, ban 이 걸린 뒤에도 계속 두드려 ban 이 계속
# 밀린다 — 그 사이 **주문·손절 호출까지 같이 막힌다.**
#
# 전체를 BinanceClient 로 옮기지 않은 이유: v98~v102 가 이 raw 경로에서
# isolatedWallet 필드 문제를 잡아낸 곳이라 응답 형태가 그 코드와 얽혀 있다.
# 옮기면 조용히 깨질 위험이 크다(기존 파일 최소 수정 원칙).
# → **ban 판정만** 공유한다. 「ban 중에는 아무도 두드리지 않는다」는 예외가 없어야 한다.
#
# 🚨 호출 위치가 중요하다: **캐시 조회 뒤, 네트워크 직전**에 둔다.
#    캐시가 살아 있으면 ban 중에도 화면은 마지막 값을 계속 보여 준다.
# ═══════════════════════════════════════════════════════════════════════════
def _guard_ip_ban(where: str, testnet: bool = False) -> None:
    """IP ban 중이면 네트워크로 나가기 전에 끊는다 (ban 연장 되먹임 차단).
    Fix 494: testnet 계정은 testnet 차단만, mainnet 계정은 mainnet 차단만 본다."""
    try:
        from app.integrations.binance.client import get_ip_ban_remaining_sec, get_testnet_ban_remaining_sec
        left = get_testnet_ban_remaining_sec() if testnet else get_ip_ban_remaining_sec()
    except Exception:      # 진단 함수 때문에 화면이 죽으면 안 된다
        return
    if left > 0:
        logger.warning("[Fix116] %s: IP ban 중 — 요청 억제 (%ds 남음)", where, left)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Binance IP 차단(418) 중입니다 — {left}초 후 자동 복구됩니다. "
                   f"지금 요청을 보내면 차단이 연장됩니다 (Fix 116).",
            headers={"Retry-After": str(max(1, left))},
        )


def _note_ip_ban(resp, *, path: str = "?", params: dict | None = None) -> None:
    """418/429 응답을 전역 ban 플래그에 반영 — 이 경로가 ban 을 처음 맞아도
    모든 컨테이너가 즉시 멈추도록 (`BinanceClient._request` 와 같은 동작)."""
    try:
        # 🔍 Fix 391 (2026-09-23): 이 파일의 생짜 호출(positionRisk 2곳 + openOrders 1곳)도 계측한다.
        #   openOrders 는 symbol 없이 부르므로 **한 번에 weight 40** 이다 — 안 세면 진단이 틀어진다.
        from app.integrations.binance.client import record_external_call
        record_external_call(path, params, resp)
    except Exception:
        pass
    try:
        if getattr(resp, "status_code", 0) in (418, 429):
            from app.integrations.binance.client import _mark_ip_ban_from_response
            _mark_ip_ban_from_response(resp)
    except Exception:
        pass



class ExchangeAccountCreate(BaseModel):
    exchange_name: Literal["binance"] = Field(default="binance")
    market_type: Literal["usds_m_futures"] = Field(default="usds_m_futures")
    api_key: str = Field(..., min_length=10, max_length=200, description="거래소 API key (평문). 저장 시 자동 암호화됨")
    api_secret: str = Field(..., min_length=10, max_length=200, description="거래소 API secret (평문). 저장 시 자동 암호화됨")
    passphrase: str | None = Field(default=None, max_length=200, description="OKX 등 일부 거래소가 요구하는 추가 비밀번호. Binance 는 None")
    is_testnet: bool = Field(default=False, description="True 이면 testnet, False 이면 mainnet")
    hedge_mode_enabled: bool = Field(default=True, description="헤지모드 사용 여부 (Binance Futures 양방향 포지션)")
    daily_loss_limit_usdt: Decimal | None = Field(
        default=None, ge=0,
        description=(
            "이 계정 전용 일일 손실 한도 (USDT). 양수면 daily_loss_aggregator 가 발동 시 "
            "kill-switch 자동 활성. NULL/0 이면 settings.daily_loss_limit_usdt (global) "
            "폴백, global 도 없으면 기능 비활성."
        ),
    )


class ExchangeAccountResponse(BaseModel):
    """API key/secret 은 절대 응답에 포함하지 않는다."""

    model_config = ConfigDict(from_attributes=True)
    id: int
    exchange_name: str
    market_type: str
    is_testnet: bool
    hedge_mode_enabled: bool
    is_active: bool
    daily_loss_limit_usdt: Decimal | None = None
    # 👥 다계정 2단계 — 복제 설정 (3단계 배포 전엔 켜도 주문 없음)
    copy_enabled: bool = False
    copy_capital_ratio: Decimal | None = None
    label: str | None = None
    is_primary: bool | None = None   # 목록 조회에서만 채운다 (None = 이 응답에선 계산 안 함)


class ExchangeAccountCopySettingsUpdate(BaseModel):
    """👥 다계정 2단계 — 서브계정 복제 켜기·비율·이름. 주문은 3단계에서."""

    copy_enabled: bool
    copy_capital_ratio: Decimal | None = Field(default=None, gt=0, le=10, max_digits=8, decimal_places=4)
    label: str | None = Field(default=None, max_length=40)


class ExchangeAccountDailyLimitUpdate(BaseModel):
    """daily_loss_limit_usdt 만 부분 수정. NULL 보내면 global 폴백 모드로 전환."""

    daily_loss_limit_usdt: Decimal | None = Field(
        default=None, ge=0,
        description="None 이면 global 폴백, 양수면 계정 override, 0 이면 비활성.",
    )


class ExchangeAccountCredentialsUpdate(BaseModel):
    """API 키 회전 (testnet ↔ mainnet 전환 포함). 2026-05-07 신규.

    사용 사례:
    - testnet 운영 후 mainnet 전환 — 새 mainnet 키 + is_testnet=False 동시 변경
    - 노출된 mainnet 키 정기 회전 — 새 키만 변경 (is_testnet 미지정)
    - 키 갱신 (Binance 만료 등)

    안전 가드 (서버측):
    1. 새 키로 Binance 호출 검증 (`get_account`) 후 저장 — 실패 시 DB 변경 0
    2. is_testnet 변경 시 이 계정의 활성 strategy 존재하면 거부
       (testnet 포지션 + mainnet 키 조합은 좀비/혼란 발생)
    """
    api_key: str = Field(..., min_length=10, max_length=200, description="새 거래소 API key (평문)")
    api_secret: str = Field(..., min_length=10, max_length=200, description="새 거래소 API secret (평문)")
    passphrase: str | None = Field(
        default=None, max_length=200,
        description="OKX 등 일부 거래소가 요구. 명시적으로 공백 보내면 NULL 처리. 미지정 시 기존 값 보존.",
    )
    is_testnet: bool | None = Field(
        default=None,
        description="None 이면 기존 값 유지. True/False 명시 시 환경 전환 (활성 strategy 가드 적용).",
    )
    hedge_mode_enabled: bool | None = Field(
        default=None,
        description="None 이면 기존 값 유지. 거래소 헤지모드 설정과 일치해야 함.",
    )


def _primary_shift(mainnet_ids: set, account_id: int, to_testnet: bool) -> tuple[int, int] | None:
    """👤 Fix 529 — 이 계정의 환경 전환으로 주 계정(실계정 최소 id)이 다른 실계정으로 바뀌면 (전, 후), 아니면 None.
    실계정이 처음 생기거나(전 없음) 하나도 안 남는 경우(후 없음 = 주 계정 없음, fail-closed)는 이동이 아니다."""
    after = (set(mainnet_ids) - {account_id}) if to_testnet else (set(mainnet_ids) | {account_id})
    if mainnet_ids and after and min(mainnet_ids) != min(after):
        return (min(mainnet_ids), min(after))
    return None


def _require_hedge_mode(payload: "ExchangeAccountCreate") -> None:
    """👤 Fix 529 (다계정 A안 1단계) — 실계정 등록 전에 바이낸스에 포지션 모드를 물어 양방향(Hedge)인지 확인한다.

    우리 주문은 positionSide(LONG/SHORT)를 나눠 보내므로 단방향 계정은 주문이 거절된다 → 등록을 막고 이유를 알린다.
    조회 실패(키 오류·IP 제한·선물 권한 없음) = 등록하지 않는다(쓸 수 없는 키). 🚨 키·서명은 로그·응답에 넣지 않는다.
    테스트넷 등록은 확인하지 않는다(기존 동작 유지).
    """
    if payload.is_testnet:
        return
    try:
        client = BinanceClient(api_key=payload.api_key, api_secret=payload.api_secret, is_testnet=False)
        res = client._request("GET", "/fapi/v1/positionSide/dual", signed=True)
    except Exception as e:  # noqa: BLE001
        logger.warning("Fix529 새 계정 포지션 모드 조회 실패: %s", type(e).__name__)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="바이낸스 선물 조회 실패 — API 키의 「Enable Futures」 권한·IP 제한(서버 IP 허용)·선물 개설을 확인해 주세요",
        ) from None
    dual = res.get("dualSidePosition") if isinstance(res, dict) else None
    if dual is not True and str(dual).lower() != "true":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="이 계정은 단방향(One-way) 모드입니다 — 바이낸스 선물 설정에서 「양방향(Hedge Mode)」로 바꾼 뒤 등록해 주세요",
        )


@router.post("", response_model=ExchangeAccountResponse, status_code=status.HTTP_201_CREATED)
def create_exchange_account(
    payload: ExchangeAccountCreate,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
) -> ExchangeAccountResponse:
    """거래소 API 키를 등록한다. api_key / api_secret 은 자동으로 암호화되어 저장된다."""
    _require_hedge_mode(payload)   # 👤 Fix 529: 실계정은 양방향(Hedge) 모드만 등록
    try:
        api_key_enc = encrypt_text(payload.api_key)
        api_secret_enc = encrypt_text(payload.api_secret)
        passphrase_enc = encrypt_text(payload.passphrase) if payload.passphrase else None
    except Exception as e:
        # 🚨 보안: 암호화 예외 문자열에 **평문 키가 섞여 나올 수 있다**(인코딩/타입 오류는
        #   입력값을 메시지에 담는 경우가 있다). 사유는 서버 로그에만 남긴다.
        logger.error("거래소 키 암호화 실패: user_id=%s", user_id, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="자격증명 암호화에 실패했습니다 (서버 로그 확인)",
        ) from e

    account = ExchangeAccount(
        user_id=user_id,
        exchange_name=payload.exchange_name,
        market_type=payload.market_type,
        api_key_enc=api_key_enc,
        api_secret_enc=api_secret_enc,
        passphrase_enc=passphrase_enc,
        is_testnet=payload.is_testnet,
        hedge_mode_enabled=payload.hedge_mode_enabled,
        is_active=True,
        daily_loss_limit_usdt=payload.daily_loss_limit_usdt,
    )
    db.add(account)
    try:
        db.commit()
        db.refresh(account)
    except Exception as e:  # pragma: no cover
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e
    return ExchangeAccountResponse.model_validate(account)


@router.get("", response_model=list[ExchangeAccountResponse])
def list_exchange_accounts(
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
) -> list[ExchangeAccountResponse]:
    """본인이 등록한 거래소 계정 목록을 조회한다 (api_key/secret 미포함)."""
    rows = db.execute(
        select(ExchangeAccount)
        .where(ExchangeAccount.user_id == user_id)
        .order_by(ExchangeAccount.id.desc())
    ).scalars().all()
    from app.services.primary_account import primary_account_id
    try:
        pid = primary_account_id(db)
    except Exception:  # noqa: BLE001
        pid = None
    out = []
    for r in rows:
        resp = ExchangeAccountResponse.model_validate(r)
        resp.is_primary = (pid is not None and r.id == pid)
        out.append(resp)
    return out


@router.patch("/{exchange_account_id}/credentials", response_model=ExchangeAccountResponse)
def update_credentials(
    exchange_account_id: int,
    payload: ExchangeAccountCredentialsUpdate,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
) -> ExchangeAccountResponse:
    """거래소 API 키 회전 + 옵션으로 testnet ↔ mainnet 전환 (2026-05-07).

    검증 흐름:
    1. 계정 소유 확인
    2. is_testnet 변경 의도면: 이 계정의 활성 strategy 가 0건이어야 함 (가드)
    3. 새 키로 Binance get_account 호출 — 인증 실패 시 거부
    4. Fernet 암호화 + DB commit
    5. NotificationService.send_system_alert 로 변경 이력 기록 (audit trail)
    """
    from app.core.strategy_status import TERMINAL_STATUSES
    from app.models.strategy_instance import StrategyInstance

    account = db.execute(
        select(ExchangeAccount)
        .where(ExchangeAccount.id == exchange_account_id)
        .where(ExchangeAccount.user_id == user_id)
    ).scalar_one_or_none()
    if not account:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Exchange account not found")

    # 1) is_testnet 토글 가드 — 활성 strategy 가 있으면 거부 (포지션 mismatch 방지)
    will_change_env = payload.is_testnet is not None and payload.is_testnet != account.is_testnet
    if will_change_env:
        active_count = db.execute(
            select(StrategyInstance)
            .where(StrategyInstance.exchange_account_id == exchange_account_id)
            .where(StrategyInstance.status.notin_(TERMINAL_STATUSES))
            .where(StrategyInstance.is_archived.is_(False))
        ).all()
        if active_count:
            old_env = "testnet" if account.is_testnet else "mainnet"
            new_env = "testnet" if payload.is_testnet else "mainnet"
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"⚠️ 환경 전환 불가 ({old_env} → {new_env}): 진행 중인 전략이 {len(active_count)}건 있습니다.\n\n"
                    "📌 testnet 포지션을 mainnet 키로 추적하면 좀비/혼란이 발생합니다.\n\n"
                    "💡 해결: 모든 활성 전략을 「⏸ 정지」 또는 「🛑 긴급 종료」 한 후 다시 시도하세요."
                ),
            )

    # 1-b) 👤 Fix 529: 환경 전환이 「주 계정」(실계정 중 최소 id)을 다른 실계정으로 바꾸면 거부 —
    #   주 계정이 조용히 서브계정으로 넘어가 거기서 자동 주문이 나가는 것을 막는다.
    if will_change_env:
        mains = set(db.execute(select(ExchangeAccount.id).where(
            ExchangeAccount.is_testnet.is_(False), ExchangeAccount.exchange_name == "binance")).scalars().all())  # primary-guard: ok (주 계정 이동 검사용 id 목록)
        shift = _primary_shift(mains, account.id, bool(payload.is_testnet))
        if shift:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(f"⚠️ 환경 전환 불가: 자동매매 주 계정이 #{shift[0]} → #{shift[1]} 로 바뀝니다. "
                        "다른 실계정이 등록된 상태에서는 주 계정을 바꾸지 않습니다 (Fix 529)."),
            )

    # 2) 새 키로 Binance 호출 검증 — 실패 시 DB 변경 0
    effective_is_testnet = payload.is_testnet if payload.is_testnet is not None else account.is_testnet
    try:
        client = BinanceClient(
            api_key=payload.api_key,
            api_secret=payload.api_secret,
            is_testnet=effective_is_testnet,
        )
        client.get_account()  # 인증 검증 (잔액 확인 부가효과)
    except Exception as e:
        logger.warning(
            "PATCH credentials Binance call failed: account_id=%s is_testnet=%s error=%s",
            exchange_account_id, effective_is_testnet, e,
        )
        env_str = "testnet" if effective_is_testnet else "mainnet"
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"🔑 새 API 키로 Binance ({env_str}) 인증 실패\n\n"
                f"📋 상세: {e}\n\n"
                "💡 점검 사항:\n"
                "  • API 키/시크릿 정확히 복사했는지 (앞뒤 공백 X)\n"
                "  • Futures 권한 활성 (Spot Trading 만 활성이면 거부)\n"
                "  • IP Whitelist 에 VPS IP (152.42.232.195) 등록\n"
                "  • testnet/mainnet 환경 일치 (testnet 키를 mainnet 으로 등록 X)"
            ),
        ) from e

    # 3) 검증 성공 — 암호화 + 저장
    try:
        account.api_key_enc = encrypt_text(payload.api_key)
        account.api_secret_enc = encrypt_text(payload.api_secret)
        if payload.passphrase is not None:
            account.passphrase_enc = encrypt_text(payload.passphrase) if payload.passphrase else None
        if payload.is_testnet is not None:
            account.is_testnet = payload.is_testnet
        if payload.hedge_mode_enabled is not None:
            account.hedge_mode_enabled = payload.hedge_mode_enabled
        db.commit()
        db.refresh(account)
    except Exception as e:
        db.rollback()
        # 🚨 보안: SQLAlchemy 오류 문자열에는 실행된 SQL 과 **바인딩 파라미터**가 붙는다
        #   (= `api_key_enc` / `api_secret_enc` 암호문이 그대로). 응답에 넣지 않는다.
        logger.error("거래소 키 회전 저장 실패: account_id=%s", exchange_account_id, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="키 저장에 실패했습니다 (암호화 또는 DB — 서버 로그 확인)",
        ) from e

    # 4) Audit 알림 — 키 회전은 보안 사건이라 텔레그램 + DB 기록
    try:
        from app.services.notification_service import NotificationService
        env_str = "testnet" if account.is_testnet else "mainnet"
        env_change = (
            f" + 환경 {('mainnet' if account.is_testnet else 'testnet')} → {env_str}"
            if will_change_env else ""
        )
        NotificationService(db).send_system_alert(
            title=f"🔑 [API 키 변경] account #{exchange_account_id}",
            body=(
                f"거래소: {account.exchange_name} · 환경: {env_str}{env_change}\n"
                "검증: get_account 성공 후 저장.\n"
                "이전 키 무효화됨 — 외부 시스템 (별도 봇 등) 에서 옛 키 사용 중이면 갱신 필요."
            ),
        )
    except Exception:
        pass  # audit 실패는 본 작업 성공 영향 X

    return ExchangeAccountResponse.model_validate(account)


@router.patch("/{exchange_account_id}/daily-loss-limit", response_model=ExchangeAccountResponse)
def update_daily_loss_limit(
    exchange_account_id: int,
    payload: ExchangeAccountDailyLimitUpdate,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
) -> ExchangeAccountResponse:
    """계정 전용 일일 손실 한도 수정. NULL → global 폴백, 양수 → override, 0 → 비활성.

    daily_loss_aggregator 가 다음 사이클 (1분 내) 에 새 값으로 반영.
    """
    account = db.execute(
        select(ExchangeAccount)
        .where(ExchangeAccount.id == exchange_account_id)
        .where(ExchangeAccount.user_id == user_id)
    ).scalar_one_or_none()
    if not account:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Exchange account not found")
    account.daily_loss_limit_usdt = payload.daily_loss_limit_usdt
    db.commit()
    db.refresh(account)
    return ExchangeAccountResponse.model_validate(account)


@router.patch("/{exchange_account_id}/copy-settings", response_model=ExchangeAccountResponse)
def update_copy_settings(
    exchange_account_id: int,
    payload: ExchangeAccountCopySettingsUpdate,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
) -> ExchangeAccountResponse:
    """👥 다계정 2단계 — 서브계정 복제 설정. 켜기는 주 계정이 아닌 실계정 + 0 < 비율 ≤ 상한(copy_ratio_max)만.

    끄기는 언제나 허용(비율·이름은 그대로 저장). 🚨 키·서명은 기록하지 않는다. 주문은 3단계 배포 뒤.
    """
    from app.models.risk_event import RiskEvent
    from app.services.copy_accounts import ratio_max
    from app.services.primary_account import primary_account_id

    account = db.execute(
        select(ExchangeAccount)
        .where(ExchangeAccount.id == exchange_account_id)
        .where(ExchangeAccount.user_id == user_id)
    ).scalar_one_or_none()
    if not account:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Exchange account not found")

    label = payload.label.strip() if payload.label is not None else None
    label = label or None
    ratio = payload.copy_capital_ratio
    try:
        pid = primary_account_id(db)
    except Exception:  # noqa: BLE001
        pid = None
    is_primary = pid is not None and account.id == pid
    if payload.copy_enabled:
        if is_primary:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="주 계정은 복제 대상이 될 수 없습니다")
        if account.is_testnet:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="테스트넷 계정은 복제할 수 없습니다 (실계정만)")
        mx = ratio_max(db)
        if ratio is None or ratio <= 0 or ratio > mx:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"복제 비율은 0 초과 {mx} 이하로 넣어 주세요 (상한 = 설정 copy_ratio_max)",
            )

    before = {
        "copy_enabled": bool(account.copy_enabled),
        "copy_capital_ratio": str(account.copy_capital_ratio) if account.copy_capital_ratio is not None else None,
        "label": account.label,
    }
    account.copy_enabled = bool(payload.copy_enabled)
    account.copy_capital_ratio = ratio
    account.label = label
    after = {
        "copy_enabled": account.copy_enabled,
        "copy_capital_ratio": str(ratio) if ratio is not None else None,
        "label": label,
    }
    db.add(RiskEvent(
        strategy_instance_id=None,
        event_type="COPY_SETTINGS_CHANGED",
        severity="INFO",
        title=f"계정 #{account.id} 복제 설정 변경",
        message=f"copy {before['copy_enabled']}→{after['copy_enabled']} · 비율 {before['copy_capital_ratio']}→{after['copy_capital_ratio']}",
        event_payload={"exchange_account_id": account.id, "user_id": user_id, "before": before, "after": after},
    ))
    db.commit()
    db.refresh(account)
    resp = ExchangeAccountResponse.model_validate(account)
    resp.is_primary = is_primary
    return resp



# ═══════════════════════════════════════════════════════════════════════════
# 👥 다계정 4단계 (2026-12-09 Fix 536) — 복제 전역 스위치 copy_orders_mode 켜기·끄기 + 서브계정 상태 한 화면
#   켜기·끄기는 사장님만(화면 버튼). 이 API 는 설정 1줄을 쓰고 RiskEvent 로 남긴다. 주문은 내지 않는다.
#   경고(막지 않음): 복제 켠 계정이 없음 · 일일 손실 한도 없음 · 사용자 스트림 끊김 · 계정 Kill-Switch 켜짐.
# ═══════════════════════════════════════════════════════════════════════════
class CopyModeUpdate(BaseModel):
    mode: Literal["on", "off"]


def copy_mode_status(db: Session, *, redis_get=None) -> dict:
    """복제 스위치 + 복제 켠 서브계정별 상태(비율·한도·KS·스트림·열린 자식 수)와 경고. 키·잔액 조회 없음(DB·Redis 만)."""
    from sqlalchemy import func

    from app.core.config import settings as _settings
    from app.core.strategy_status import ACTIVE_LIKE
    from app.models.strategy_instance import StrategyInstance
    from app.services.account_kill_switch_service import AccountKillSwitchService
    from app.services.copy_accounts import ratio_max
    from app.services.copy_orders import mode_on
    from app.services.primary_account import primary_account_id

    try:
        pid = primary_account_id(db)
    except Exception:  # noqa: BLE001
        pid = None
    accounts = db.execute(select(ExchangeAccount).order_by(ExchangeAccount.id.asc())).scalars().all()
    ks = AccountKillSwitchService(db)
    open_children = dict(db.execute(
        select(StrategyInstance.exchange_account_id, func.count(StrategyInstance.id))
        .where(StrategyInstance.copy_parent_id.is_not(None), StrategyInstance.status.in_(tuple(ACTIVE_LIKE)),
               StrategyInstance.is_archived.is_(False))
        .group_by(StrategyInstance.exchange_account_id)
    ).all())
    g = _settings.daily_loss_limit_usdt
    out_accounts, warnings = [], []
    for a in accounts:
        if a.is_testnet or (pid is not None and a.id == pid) or not a.copy_enabled:
            continue
        lim = a.daily_loss_limit_usdt if (a.daily_loss_limit_usdt is not None and a.daily_loss_limit_usdt > 0) else (
            Decimal(str(g)) if g and g > 0 else None)
        stream = None
        if redis_get is not None:
            try:
                v = redis_get(f"health:user_stream:connected:{a.id}")
                stream = (v in (b"1", "1")) if v is not None else False
            except Exception:  # noqa: BLE001
                stream = None
        ks_on = bool(ks.is_enabled(a.id))
        name = a.label or f"#{a.id}"
        row = {"id": a.id, "label": a.label, "active": bool(a.is_active), "hedge": bool(a.hedge_mode_enabled),
               "ratio": str(a.copy_capital_ratio) if a.copy_capital_ratio is not None else None,
               "daily_loss_limit": format(Decimal(str(lim)).normalize(), "f") if lim is not None else None, "kill_switch": ks_on,
               "stream_connected": stream, "open_children": int(open_children.get(a.id, 0))}
        out_accounts.append(row)
        if not a.is_active:
            warnings.append(f"{name}: 계정이 꺼져 있음 — 복제 대상에서 빠짐")
        if not a.hedge_mode_enabled:
            warnings.append(f"{name}: 양방향(Hedge) 아님 — 복제 대상에서 빠짐")
        if lim is None:
            warnings.append(f"{name}: 일일 손실 한도 없음 — 이 계정만 따로 멈추는 장치가 없음(주 계정 가족 손실 차단기·건별 손절은 같이 적용)")
        if ks_on:
            warnings.append(f"{name}: Kill-Switch 켜짐 — 복제 대상에서 빠짐")
        if stream is False:
            warnings.append(f"{name}: 사용자 스트림 끊김(켠 뒤 5분 안에 붙음) — 체결·포지션 갱신 늦음")
        elif stream is None:
            warnings.append(f"{name}: 사용자 스트림 상태를 확인할 수 없음(Redis) — 연결 여부 모름")
    if not out_accounts:
        warnings.append("복제를 켠 서브계정이 없음 — 스위치를 켜도 복제되지 않음")
    try:
        mx = str(ratio_max(db))
    except Exception:  # noqa: BLE001
        mx = None
    # Fix 539: 화면 예시용 — 지금 실주문 가족(급등 정점 SHORT) 증거금. 없으면 None(화면은 비율만 보여 준다)
    try:
        from app.models.system_setting import SystemSetting as _SS
        _m = db.get(_SS, "pumpflip_margin_usdt")
        ex_margin = format(Decimal(str(_m.value)).normalize(), "f") if _m is not None and _m.value not in (None, "") else None
    except Exception:  # noqa: BLE001
        ex_margin = None
    return {"mode": "on" if mode_on(db) else "off", "primary_account_id": pid, "ratio_max": mx,
            "accounts": out_accounts, "warnings": warnings, "example_parent_margin": ex_margin}


def _redis_get_or_none():
    try:
        from app.core.redis_client import get_redis_client
        return get_redis_client().get
    except Exception:  # noqa: BLE001
        return None


@router.get("/copy-mode")
def get_copy_mode(db: Session = Depends(get_db), user_id: int = Depends(get_current_user_id)) -> dict:
    return copy_mode_status(db, redis_get=_redis_get_or_none())


@router.put("/copy-mode")
def put_copy_mode(payload: CopyModeUpdate, db: Session = Depends(get_db),
                  user_id: int = Depends(get_current_user_id)) -> dict:
    from app.models.risk_event import RiskEvent
    from app.models.system_setting import SystemSetting
    from app.services.copy_orders import MODE_KEY, mode_on

    before = "on" if mode_on(db) else "off"
    row = db.get(SystemSetting, MODE_KEY)
    if row is None:
        row = SystemSetting(key=MODE_KEY, value=payload.mode,
                            description="👥 다계정 복제 주문 전역 스위치 on/off (Fix 535·536 · 켜기는 사장님)")
        db.add(row)
    else:
        row.value = payload.mode
    row.updated_by = user_id
    db.add(RiskEvent(
        strategy_instance_id=None, event_type="COPY_MODE_CHANGED",
        severity="WARN" if payload.mode == "on" else "INFO",
        title=f"👥 서브계정 복제 {'켬' if payload.mode == 'on' else '끔'}",
        message=f"copy_orders_mode {before}→{payload.mode}",
        event_payload={"user_id": user_id, "before": before, "after": payload.mode},
    ))
    db.commit()
    return copy_mode_status(db, redis_get=_redis_get_or_none())


class BalanceResponse(BaseModel):
    """거래소 잔액 + 마진 사용 현황 (Binance /fapi/v2/account 기반)."""

    exchange_account_id: int
    is_testnet: bool
    asset: str = "USDT"
    # 지갑 잔액 (실현 손익 누적)
    total_wallet_balance: Decimal
    # 미실현 손익 (모든 활성 포지션)
    total_unrealized_pnl: Decimal
    # 마진 잔액 (wallet + unrealized)
    total_margin_balance: Decimal
    # 사용 가능한 잔액 (Binance availableBalance — 현재 사용 마진만 차감)
    available_balance: Decimal
    # 활성 포지션의 초기 마진
    total_position_initial_margin: Decimal
    # 미체결 주문의 초기 마진
    total_open_order_initial_margin: Decimal
    # 유지 마진 (강제 청산 임계)
    total_maint_margin: Decimal
    # 마진 비율 (margin_balance 대비 maint_margin) — 1.0 이상이면 청산 위험
    margin_ratio_pct: Decimal
    # 활성 포지션 수
    open_positions_count: int
    # 2026-06-01 사장님 요구 fix — 「전체 단계 예약」 모드:
    # 시스템 안전 운영의 핵심 사상. 사장님이 새 strategy 만들 때 진짜 가용 잔액
    # 확인 + 자동 4/5단계 진입 시 마진 부족(-2019) 절대 안 발생 보장.
    reserved_for_strategies: Decimal = Decimal("0")  # active strategy 의 마진 합 (5단계 풀 예약, 마진 단위)
    our_available_balance: Decimal = Decimal("0")    # wallet - reserved (사장님 가용 잔액)
    active_strategy_count: int = 0                    # 활성 strategy 수 (예약에 포함된 것)
    # 🌟 2026-06-09 사장님 130% 정책 신 필드 (= 신 전략 세팅 가용)
    wallet_limit_130: Decimal = Decimal("0")          # wallet × 1.30 = 마진 한도
    new_strategy_available: Decimal = Decimal("0")    # wallet × 1.30 - reserved (= 신 전략 추가 가능)


@router.get("/{exchange_account_id}/balance", response_model=BalanceResponse)
def get_balance(
    exchange_account_id: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
) -> BalanceResponse:
    """거래소 잔액 + 마진 사용 현황 실시간 조회.

    UI 의 잔액 카드 + 새 전략 진입 시 사전 체크용. mainnet/testnet 모두 지원.
    """
    account = db.execute(
        select(ExchangeAccount)
        .where(ExchangeAccount.id == exchange_account_id)
        .where(ExchangeAccount.user_id == user_id)
    ).scalar_one_or_none()
    if not account:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Exchange account not found")

    # 2026-06-02 (#28 보강): Redis 캐시 15초 — frontend 5초 polling 부담 완화.
    # 캐시는 Binance accountInfo 응답만 (reserved 계산은 매번 — strategy 가 자주 바뀜).
    import json as _json
    from app.core.redis_client import get_redis_client
    _info_cache_key = f"binance:account_info:{exchange_account_id}"
    _redis = None
    info = None
    try:
        _redis = get_redis_client()
        cached = _redis.get(_info_cache_key)
        if cached:
            info = _json.loads(cached)
    except Exception:
        pass

    if info is None:
        try:
            client = BinanceClient(
                api_key=decrypt_text(account.api_key_enc),
                api_secret=decrypt_text(account.api_secret_enc),
                is_testnet=account.is_testnet,
            )
            info = client.get_account()
        except Exception as e:
            # 🚨 보안 (2026-09-03 적대적 검증): 예외 문자열을 응답 detail 에 넣지 않는다.
            #   client._request 는 `requests.RequestException` 을 `network error: {e}` 로 감싸는데,
            #   ConnectionError/Timeout 메시지에는 요청 URL 전체(= 서명 호출이므로
            #   `signature=<hmac>` 포함)가 들어 있다. 그게 브라우저 body 로 나간다.
            logger.error(
                "get_balance Binance call failed: account_id=%s", exchange_account_id, exc_info=True,
            )
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Binance 잔액 조회에 실패했습니다 (서버 로그 확인)",
            ) from e
        # 캐시 저장 (Decimal → str)
        if _redis is not None:
            try:
                _redis.setex(_info_cache_key, 15, _json.dumps(info, default=str))
            except Exception:
                pass

    def _d(v) -> Decimal:
        return Decimal(str(v)) if v is not None else Decimal("0")

    total_wallet = _d(info.get("totalWalletBalance"))
    total_unrealized = _d(info.get("totalUnrealizedProfit"))
    total_margin = _d(info.get("totalMarginBalance"))
    total_init_margin = _d(info.get("totalPositionInitialMargin"))
    total_open_order_margin = _d(info.get("totalOpenOrderInitialMargin"))
    total_maint = _d(info.get("totalMaintMargin"))
    available = _d(info.get("availableBalance"))
    margin_ratio = (total_maint / total_margin * 100).quantize(Decimal("0.01")) if total_margin > 0 else Decimal("0")
    positions = info.get("positions") or []
    open_count = sum(1 for p in positions if _d(p.get("positionAmt")) != 0)

    # 2026-06-01 사장님 요구 fix — 「전체 단계 예약」 모드 계산:
    # 활성 strategy 들의 total_capital 합 = 5단계 풀 자본 예약.
    # 사장님 가용 잔액 = wallet - 예약. 자동 stage 진입 시 마진 부족 절대 안 발생 보장.
    #
    # 2026-06-02 보강 (#31): 수동 증거금/포지션 추가 반영.
    # 문제: 사장님이 「💰 증거금 추가」 또는 「💉 포지션 추가」 클릭 후 실 사용 자본이
    #       template.total_capital 초과해도 reserved 가 안 늘어 → our_available 과대 표시.
    # 해결: 각 strategy 별 max(계획_total_capital, Binance_실_init_margin) 사용.
    #       Binance 측 실 사용 자본 > 계획 → 그 값 사용 (안전 측).
    #       Binance 측 실 사용 자본 ≤ 계획 → 계획값 유지 (5단계 풀 예약 보장).
    from app.models.strategy_instance import StrategyInstance
    from app.core.strategy_status import TERMINAL_STATUSES
    active_strategies = db.execute(
        select(StrategyInstance)
        .where(StrategyInstance.exchange_account_id == exchange_account_id)
        .where(StrategyInstance.is_archived.is_(False))
        .where(StrategyInstance.status.notin_(TERMINAL_STATUSES))
    ).scalars().all()

    # Binance positions 중 active strategy 의 symbol 매칭 → 실 init_margin 추출.
    # 🚨 2026-07-17 v98 사장님 CRITICAL fix: /fapi/v2/positionRisk 별도 호출!
    # 사장님 report: v97 후에도 실 6,768 (Binance UI 10,673 = 여전히 잘못!)
    # 원인: /fapi/v2/account (get_account) = isolatedWallet 필드 = 없거나 다른 값!
    # 진짜 fix: /fapi/v2/positionRisk API = isolatedMargin = 정확 (사장님 「증거금 추가」 반영!)
    #          = 「전략 인스턴스」 아래 Binance 비교 행에서 사용 = 10,673 확인!
    active_symbols_upper = {(s.symbol or "").upper() for s in active_strategies}
    binance_margin_by_symbol: dict[str, Decimal] = {}
    # 1) fallback = 옛 계산 (account.positions)
    for p in positions:
        sym_upper = (p.get("symbol") or "").upper()
        if not sym_upper or sym_upper not in active_symbols_upper:
            continue
        iso_wallet = _d(p.get("isolatedWallet"))
        iso_margin = _d(p.get("isolatedMargin"))
        init = _d(p.get("positionInitialMargin"))
        actual_margin = max(iso_wallet, iso_margin, init)
        prev = binance_margin_by_symbol.get(sym_upper, Decimal("0"))
        binance_margin_by_symbol[sym_upper] = prev + actual_margin

    # 🌟 v99 사장님 CRITICAL fix: /fapi/v2/positionRisk = REPLACE (max 아니라!)
    # v98 실패 = max 사용해서 = 옛 fallback 값 우선 = silent bug!
    # v99 = REPLACE + 강력 진단 로그 = 확실 override!
    # Redis 캐시 5초 (v98 15초에서 단축 = 빠른 갱신)
    _pr_debug_info = "positionRisk 호출 시도 X"
    try:
        _pr_cache_key = f"binance:position_risk:{exchange_account_id}"
        _pr_data = None
        _pr_from_cache = False
        if _redis is not None:
            _pr_cached = _redis.get(_pr_cache_key)
            if _pr_cached:
                _pr_data = _json.loads(_pr_cached)
                _pr_from_cache = True
        if _pr_data is None:
            import hashlib as _hashlib
            import hmac as _hmac
            import time as _time_v99
            import requests as _requests
            _ak = decrypt_text(account.api_key_enc)
            _sk = decrypt_text(account.api_secret_enc)
            _base = "https://testnet.binancefuture.com" if account.is_testnet else "https://fapi.binance.com"
            _ts_v99 = int(_time_v99.time() * 1000)
            _qs = f"timestamp={_ts_v99}&recvWindow=5000"
            _sig = _hmac.new(_sk.encode(), _qs.encode(), _hashlib.sha256).hexdigest()
            _guard_ip_ban("balance/positionRisk", bool(account.is_testnet))   # 🚨 네트워크 직전 (캐시 미스일 때만 여기 온다)
            _resp = _requests.get(
                f"{_base}/fapi/v2/positionRisk?{_qs}&signature={_sig}",
                headers={"X-MBX-APIKEY": _ak},
                timeout=10,
            )
            _note_ip_ban(_resp, path="/fapi/v2/positionRisk")   # 🚨 차단기 + 🔍 Fix 391 계수(weight 5)
            _resp.raise_for_status()
            _pr_data = _resp.json()
            if _redis is not None:
                try:
                    _redis.setex(_pr_cache_key, 5, _json.dumps(_pr_data, default=str))
                except Exception:
                    pass
        # 🚨 v102 사장님 CRITICAL fix: isolatedWallet 사용 (upnl 무관!)
        # 사장님 report: '실투자금이 손실관련이 없어야 하는데 손실에 따라 변동'
        # 옛 v99: isolatedMargin = isolatedWallet + upnl (손실 시 감소!)
        # 신 v102: isolatedWallet = 사장님 이체 원 자본 (upnl 무관 = 고정!)
        # positionRisk 응답 필드:
        #   - isolatedMargin: wallet + upnl (변동!) ❌ 사장님 사상 X
        #   - isolatedWallet: 이체 원 자본 (고정!) ✅ 사장님 사상 O
        _pr_by_symbol: dict[str, Decimal] = {}
        _pr_debug_rows = []
        for _pr in (_pr_data or []):
            _pr_sym = (_pr.get("symbol") or "").upper()
            if not _pr_sym or _pr_sym not in active_symbols_upper:
                continue
            try:
                _pr_iso_wallet = Decimal(str(_pr.get("isolatedWallet") or "0"))
            except Exception:
                _pr_iso_wallet = Decimal("0")
            try:
                _pr_iso_margin = Decimal(str(_pr.get("isolatedMargin") or "0"))
            except Exception:
                _pr_iso_margin = Decimal("0")
            _pr_amt = _pr.get("positionAmt", "0")
            _pr_side = _pr.get("positionSide", "BOTH")
            _pr_debug_rows.append(
                f"{_pr_sym}:{_pr_side} amt={_pr_amt} wallet={_pr_iso_wallet} margin={_pr_iso_margin}"
            )
            # 🚨 v102: isolatedWallet 우선 (사장님 사상 = 원 자본!)
            # fallback = isolatedMargin (옛 로직)
            _pr_iso = _pr_iso_wallet if _pr_iso_wallet > 0 else _pr_iso_margin
            if _pr_iso > 0:
                _pr_by_symbol[_pr_sym] = _pr_by_symbol.get(_pr_sym, Decimal("0")) + _pr_iso
        # 🚨 v99 CRITICAL: REPLACE (max 아니라!) - 사장님 「증거금 추가」 100% 반영 보장!
        # 옛 v98 = max(_prev_val, _iso_val) = 만약 옛 fallback 값이 더 크면 = 잘못 override!
        # 신 v99 = 완전 REPLACE = positionRisk 값 = 절대 진실!
        for _sym, _iso_val in _pr_by_symbol.items():
            _old_val = binance_margin_by_symbol.get(_sym, Decimal("0"))
            binance_margin_by_symbol[_sym] = _iso_val  # REPLACE!
            logger.warning(
                "v99 REPLACE margin: %s: fallback=%s → positionRisk=%s (사장님 「증거금 추가」 반영!)",
                _sym, _old_val, _iso_val
            )
        _pr_debug_info = (
            f"positionRisk 성공: cache={_pr_from_cache}, "
            f"rows={len(_pr_data or [])}, "
            f"active_symbols={len(active_symbols_upper)}, "
            f"matched_positions={len(_pr_by_symbol)}, "
            f"details={_pr_debug_rows[:5]}"
        )
        logger.warning("v99 positionRisk 진단: %s", _pr_debug_info)
    except Exception as _pr_err:
        _pr_debug_info = f"positionRisk 호출 실패: {_pr_err}"
        logger.error(
            "v99 positionRisk 호출 실패 (fallback to account.positions): %s", _pr_err,
            exc_info=True
        )

    # 🚨 2026-06-08 사장님 critical 진짜 사상 fix v5 (= fix v3+v4 진단 후 발견):
    #
    # fix v4 진단 endpoint 결과 (사장님 직접 확인):
    #   BEATUSDT: plans_sum=4200 vs actual=4174 → max=4200 → reserved-actual=26
    #   VELVET:   plans_sum=2420 vs actual=3297 → max=3297 → reserved-actual=0
    #   합산:     reservedSum 6620 - actualMarginSum 7471 = -851 → max(0,-851)=0!
    #
    # 진짜 원인:
    # - 사장님 「💉 포지션 추가」 + 「💰 증거금 추가」 = 실 lock > 사장님 입력 합
    # - max(plans_sum, actual) = actual (= 더 큼) = reserved-actual = 0!
    #
    # 진짜 사장님 사상 fix v5:
    # → reserved = actual + 미진입_단계_planned_capital 합
    # → "실 lock (= 진입 단계) + 앞으로 lock 될 예정 (= 미진입 단계)" = 전체 예약
    # → 사장님 BEATUSDT: actual 4174 + 미진입 (1000+1500) = 6674 → 표시 2500 ✅
    # → 사장님 VELVET: actual 3297 + 미진입 (1000) = 4297 → 표시 1000 ✅
    # → 합계 3500 USDT (= 사장님 본래 직관 정확!)
    from app.models.strategy_stage_plan import StrategyStagePlan
    strategy_ids = [s.id for s in active_strategies]
    untriggered_sum_by_strategy: dict[int, Decimal] = {}
    has_plans_by_strategy: dict[int, bool] = {}
    if strategy_ids:
        all_plans = db.execute(
            select(StrategyStagePlan)
            .where(StrategyStagePlan.strategy_instance_id.in_(strategy_ids))
        ).scalars().all()
        for p in all_plans:
            has_plans_by_strategy[p.strategy_instance_id] = True
            # 미진입 단계 만 (= is_enabled=True AND is_triggered=False)
            if p.is_enabled and not p.is_triggered:
                prev = untriggered_sum_by_strategy.get(p.strategy_instance_id, Decimal("0"))
                untriggered_sum_by_strategy[p.strategy_instance_id] = (
                    prev + (p.planned_capital or Decimal("0"))
                )

    # template 도 보조 fallback 으로 보존 (= 옛 PR #131 안전망)
    from app.models.strategy_template import StrategyTemplate
    template_ids = {s.strategy_template_id for s in active_strategies if s.strategy_template_id}
    templates_map = (
        {t.id: t for t in db.query(StrategyTemplate).filter(StrategyTemplate.id.in_(template_ids)).all()}
        if template_ids else {}
    )

    # 🚨 2026-07-24 v127 CRITICAL: 미체결 ad-hoc LIMIT 마진 예약 계산!
    #   사장님 -2019 사고 근본 원인: 「💉 포지션 추가 LIMIT」 미체결 = _reserved_one 계산에서 완전 누락!
    #   = 신 전략 130% 검증도 miss → 사장님 -2019 재발 위험!
    #   fix: Orders 테이블에서 미체결 ad-hoc LIMIT (stage_no IS NULL) 의 marginal 합 추가.
    from app.models.order import Order as _OrderModel
    from sqlalchemy import and_ as _and_
    adhoc_limit_margin_by_strategy: dict[int, Decimal] = {}
    if active_strategies:
        _sids = [s.id for s in active_strategies]
        _adhoc_rows = db.query(
            _OrderModel.strategy_instance_id,
            _OrderModel.orig_qty,
            _OrderModel.price,
        ).filter(
            _and_(
                _OrderModel.strategy_instance_id.in_(_sids),
                _OrderModel.stage_no.is_(None),
                _OrderModel.purpose == "ENTRY",
                _OrderModel.order_type == "LIMIT",
                _OrderModel.status.in_(["NEW", "PARTIALLY_FILLED"]),
            )
        ).all()
        _s_lev = {s.id: Decimal(str(s.leverage or 1)) for s in active_strategies}
        for _sid, _oqty, _px in _adhoc_rows:
            if _oqty is None or _px is None:
                continue
            try:
                _notional = Decimal(str(_oqty)) * Decimal(str(_px))
                _lev = _s_lev.get(_sid, Decimal("1"))
                _margin = _notional / _lev if _lev > 0 else _notional
                adhoc_limit_margin_by_strategy[_sid] = (
                    adhoc_limit_margin_by_strategy.get(_sid, Decimal("0")) + _margin
                )
            except Exception:
                continue

    def _reserved_one(s) -> Decimal:
        actual = binance_margin_by_symbol.get((s.symbol or "").upper(), Decimal("0"))
        # 🚨 v101 사장님 CRITICAL fix: capital = 마진 (같은 단위, 나눗셈 X!)
        # 사장님 report: 수정 모드에서 3단계 1000 + 4단계 1000 = 총 2000 입력
        #                But 대시보드 예약 = 1000 만 표시 (2000 / 2)!
        # 옛 v6 (2026-06-09) 코멘트: "예약 = 자본 / leverage = 마진"
        #   = 옛 개발자 오해! 사장님 「자본」 입력 = 이미 마진!
        # v101 fix: untriggered_capital 그대로 사용 (사장님 표시 = 사장님 입력값!)
        # PR #57 헌법: SL = total_capital × sl_pct = 자본 (= 마진!) 기준
        # 🚨 v127 (2026-07-24): 미체결 ad-hoc LIMIT 마진 = 항상 포함!
        lev = Decimal(str(s.leverage or 1))
        adhoc_lim = adhoc_limit_margin_by_strategy.get(s.id, Decimal("0"))
        if has_plans_by_strategy.get(s.id):
            untriggered_capital = untriggered_sum_by_strategy.get(s.id, Decimal("0"))
            # 🚨 v101 + v127: 자본 = 마진 + 미체결 ad-hoc LIMIT 마진!
            return actual + untriggered_capital + adhoc_lim
        # fallback 1: template stages_config (= 옛 PR #131 안전망)
        tpl = templates_map.get(s.strategy_template_id)
        stages_sum = Decimal("0")
        if tpl and tpl.stages_config:
            capitals = tpl.stages_config.get("capitals") or []
            for c in capitals:
                if c is None:
                    continue
                try:
                    stages_sum += Decimal(str(c))
                except Exception:
                    continue
        # 🚨 v127 (2026-07-24): fallback 도 v101/v112 준수 = 나눗셈 X!
        #   사장님 헌법 = capital = 이미 margin 단위!
        if stages_sum > 0:
            return max(stages_sum, actual) + adhoc_lim
        # fallback 2: total_capital (= legacy)
        planned = s.total_capital or Decimal("0")
        return max(planned, actual) + adhoc_lim

    reserved_for_strategies = sum(
        (_reserved_one(s) for s in active_strategies), Decimal("0")
    )
    our_available_balance = total_wallet - reserved_for_strategies

    # 🚨 v100 사장님 CRITICAL fix: total_init_margin = binance_margin_by_symbol 합 override!
    # 사장님 report: v99 fix 후에도 실 6767 여전히 잘못!
    # 원인: total_init_margin = info["totalPositionInitialMargin"] = /fapi/v2/account 원시 값!
    #       = initial margin only! (사장님 「증거금 추가」 반영 X!)
    # fix: binance_margin_by_symbol (v99 positionRisk 값!) 합 = 정확!
    #      = 사장님 「증거금 추가」 100% 반영!
    _new_total_init = sum(binance_margin_by_symbol.values(), Decimal("0"))
    if _new_total_init > 0:
        _old_total_init = total_init_margin
        total_init_margin = _new_total_init
        logger.warning(
            "v100 total_init_margin override: %s → %s (사장님 「증거금 추가」 반영!)",
            _old_total_init, _new_total_init
        )
    active_strategy_count = len(active_strategies)
    # 🌟 2026-06-09 v17 Phase 3: 단일 진실 모듈 사용 (= 사장님 헌법 6번)
    from app.services.capital_calculator import calc_wallet_limit, calc_new_strategy_available
    wallet_limit_130 = calc_wallet_limit(total_wallet)
    new_strategy_available = calc_new_strategy_available(total_wallet, reserved_for_strategies)
    if new_strategy_available < 0:
        new_strategy_available = Decimal("0")
    if new_strategy_available < 0:
        new_strategy_available = Decimal("0")

    return BalanceResponse(
        exchange_account_id=exchange_account_id,
        is_testnet=account.is_testnet,
        total_wallet_balance=total_wallet,
        total_unrealized_pnl=total_unrealized,
        total_margin_balance=total_margin,
        available_balance=available,
        total_position_initial_margin=total_init_margin,
        total_open_order_initial_margin=total_open_order_margin,
        total_maint_margin=total_maint,
        margin_ratio_pct=margin_ratio,
        open_positions_count=open_count,
        reserved_for_strategies=reserved_for_strategies,
        our_available_balance=our_available_balance,
        active_strategy_count=active_strategy_count,
        wallet_limit_130=wallet_limit_130,
        new_strategy_available=new_strategy_available,
    )


# 2026-06-01 (사장님 요구): 전략 인스턴스 행 아래 Binance 실데이터 인라인 표시용.
# Binance UI 의 「Positions」 탭 형식 그대로 → 우리 행과 시각적 비교 즉시 가능.
@router.get("/{account_id}/binance-positions")
def get_binance_positions(
    account_id: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
) -> dict:
    """Binance 실 포지션 snapshot — UI 비교용 (30초 Redis 캐시).

    응답 형식 = Binance UI 「Positions」 탭 컬럼명 그대로:
      symbol / size / entry_price / break_even_price / mark_price
      / liquidation_price / margin / margin_mode / leverage
      / unrealized_pnl / roi_pct
    + fetched_at (확인 시각 — UI 에 표시)
    """
    import hashlib
    import hmac
    import json
    import time
    from datetime import datetime, timezone

    import requests

    from app.core.redis_client import get_redis_client

    account = db.execute(
        select(ExchangeAccount).where(
            ExchangeAccount.id == account_id,
            ExchangeAccount.user_id == user_id,
        )
    ).scalar_one_or_none()
    if not account:
        raise HTTPException(status_code=404, detail="계정 없음 또는 본인 소유 X")

    # 30초 캐시 — 「전략 인스턴스」 dashboard refresh 가 자주 호출되므로 부담 최소화
    cache_key = f"binance:positions:account:{account_id}"
    redis = None
    try:
        redis = get_redis_client()
        cached = redis.get(cache_key)
        if cached:
            return json.loads(cached)
    except Exception:
        pass

    try:
        ak = decrypt_text(account.api_key_enc)
        sk = decrypt_text(account.api_secret_enc)
    except Exception as e:
        # 🚨 보안: 복호화 예외 문자열에는 키 조각·경로가 섞일 수 있다. 응답에 넣지 않는다.
        logger.error("binance-positions 키 복호화 실패: account_id=%s", account_id, exc_info=True)
        raise HTTPException(status_code=500, detail="거래소 자격증명을 사용할 수 없습니다") from e

    base = "https://testnet.binancefuture.com" if account.is_testnet else "https://fapi.binance.com"
    ts = int(time.time() * 1000)
    qs = f"timestamp={ts}&recvWindow=5000"
    sig = hmac.new(sk.encode(), qs.encode(), hashlib.sha256).hexdigest()
    _guard_ip_ban("binance-positions", bool(account.is_testnet))          # 🚨 네트워크 직전 (캐시 미스일 때만 여기 온다)
    try:
        r = requests.get(
            f"{base}/fapi/v2/positionRisk?{qs}&signature={sig}",
            headers={"X-MBX-APIKEY": ak},
            timeout=10,
        )
        _note_ip_ban(r, path="/fapi/v2/positionRisk")   # 🚨 차단기 + 🔍 Fix 391 계수(weight 5)
        r.raise_for_status()
        raw = r.json()
    except Exception as e:
        # 🚨 보안 (2026-09-03 적대적 검증): 예외 문자열을 응답 detail 에 넣지 않는다.
        #   서명 URL 을 f-string 으로 만들었기 때문에(`...&signature={sig}`) requests 의
        #   HTTPError / ConnectionError 메시지에는 **HMAC 서명 전체가 그대로** 들어 있다
        #   ("... for url: https://fapi.binance.com/fapi/v2/positionRisk?...&signature=<hmac>").
        #   그 detail 은 브라우저 응답 body 로 나가고, 신설 /static/perp-terminal.html 은
        #   이 엔드포인트를 3초마다 폴링하며 detail 을 화면에 그대로 찍는다.
        #   → 사유는 서버 로그에만 남기고 응답은 고정 문구로 한다.
        logger.error(
            "binance-positions positionRisk 호출 실패: account_id=%s", account_id, exc_info=True,
        )
        raise HTTPException(
            status_code=502, detail="Binance positionRisk 호출에 실패했습니다 (서버 로그 확인)",
        ) from e

    positions: dict = {}
    positions_by_side: dict = {}      # 🚨 Fix 397: "{종목}|{LONG|SHORT}" → 헤지 모드에서 다리를 구분한다
    for p in raw:
        try:
            amt = Decimal(str(p.get("positionAmt", "0")))
        except Exception:
            continue
        if amt == 0:
            continue
        entry = Decimal(str(p.get("entryPrice", "0") or "0"))
        mark = Decimal(str(p.get("markPrice", "0") or "0"))
        upnl = Decimal(str(p.get("unRealizedProfit", "0") or "0"))
        liq = Decimal(str(p.get("liquidationPrice", "0") or "0"))
        try:
            leverage = int(p.get("leverage", "1") or 1)
        except Exception:
            leverage = 1
        margin_mode = str(p.get("marginType", "isolated")).upper()
        try:
            iso_margin = Decimal(str(p.get("isolatedMargin", "0") or "0"))
        except Exception:
            iso_margin = Decimal("0")
        # ═══════════════════════════════════════════════════════════════
        # 🚨 Fix 302 (2026-09-03 사장님 「손실율 표기가 잘못된것 같고」)
        #
        #   Binance positionRisk 의 두 필드는 이름이 비슷한데 뜻이 완전히 다르다:
        #     · isolatedWallet = 실제로 넣은 증거금        (손익 무관 = 고정)
        #     · isolatedMargin = isolatedWallet + 미실현손익 (손실 나면 줄어든다)
        #
        #   여기서 `isolatedMargin` 을 분모로 쓰면 **손실이 커질수록 분모가 같이
        #   작아져** 손실률이 가속 왜곡된다. 손실이 증거금에 근접하면 -100% 를
        #   넘어 발산한다.
        #
        #   실측 (#2032 AKEUSDT SHORT, 2026-09-03):
        #     isolatedWallet   300.52   ← 사장님이 실제로 넣은 증거금
        #     isolatedMargin   150.72   ( = 300.52 - 149.80 )
        #     미실현           -149.80
        #     올바른 ROI       -149.80 / 300.52 = **-49.85%**
        #     옛 표기          -149.80 / 150.72 = **-99.39%**  (거의 2배)
        #   사장님 화면에는 -96.74% 로 떴다.
        #
        #   🚨 이 저장소는 v102 에서 **정확히 같은 함정**을 한 번 고쳤다
        #      (같은 파일 위쪽 `_pr_iso_wallet` 블록). 사장님 원문:
        #      "실투자금이 손실관련이 없어야 하는데 손실에 따라 변동".
        #      그때 계정 요약 경로만 고치고 **이 포지션 목록 경로는 남아 있었다.**
        # ═══════════════════════════════════════════════════════════════
        try:
            iso_wallet = Decimal(str(p.get("isolatedWallet", "0") or "0"))
        except Exception:
            iso_wallet = Decimal("0")
        # 원 자본 우선. 없을 때만 옛 값으로 떨어진다 (구 API/필드 결손 대비).
        iso_basis = iso_wallet if iso_wallet > 0 else iso_margin

        # ROI % = 미실현손익 / **실제로 넣은 증거금** (Binance 앱의 ROI 와 같은 정의)
        if margin_mode == "ISOLATED" and iso_basis > 0:
            roi = upnl / iso_basis * 100
            margin_display = iso_basis
        else:
            notional = abs(amt) * entry
            cross_margin = notional / leverage if leverage > 0 and notional > 0 else Decimal("0")
            roi = (upnl / cross_margin * 100) if cross_margin > 0 else Decimal("0")
            margin_display = cross_margin

        # 🚨 Fix 397 (2026-09-23): 헤지 모드 = 같은 종목에 LONG·SHORT 두 다리가 동시에 있다.
        #   종목 이름만 키로 쓰면 **뒤에 온 다리가 앞 다리를 덮는다.**
        #   사장님 실측 화면(#4564 AGTUSDT LONG): 증거금 610 인데 「10/1700 · ROI +148%」로 나왔다.
        #   같은 종목 S4 SHORT(#4549)의 증거금 10.23 이 LONG 자리를 덮어써서 분모가 10 이 된 것.
        #   → (종목, 방향) 키를 추가한다. 옛 키(종목)는 한 방향만 있을 때만 남겨 호환을 지킨다
        #     (두 다리가 있으면 옛 키는 지운다 — 덮어쓴 값을 쓰는 것보다 없는 게 안전하다).
        _side = "LONG" if amt > 0 else "SHORT"
        _entry = {
            "symbol": p["symbol"],
            "side": _side,
            "position_side": _side,
            "size": str(amt),
            "entry_price": str(entry),
            # Break Even Price 정확 값은 fapi/v2 응답에 없음 — Binance UI 는 commission 합산 표시.
            # 근사: entry_price (수수료 무시). 사장님이 commission 0.04% 가정하면 entry × 1.0008 보정 가능.
            "break_even_price": str(entry),
            "mark_price": str(mark),
            "liquidation_price": str(liq) if liq > 0 else None,
            "margin": str(margin_display.quantize(Decimal("0.01"))) if margin_display > 0 else None,
            "margin_mode": margin_mode,
            "leverage": leverage,
            "unrealized_pnl": str(upnl.quantize(Decimal("0.0001"))),
            "roi_pct": str(roi.quantize(Decimal("0.01"))),
        }
        # 옛 키(종목)는 그대로 둔다 — 이 맵을 세거나 훑는 화면들이 있다.
        # 방향까지 필요한 곳은 아래 `positions_by_side` 를 본다 (헤지 모드에서 유일한 정답).
        positions[p["symbol"]] = _entry
        positions_by_side[f"{p['symbol']}|{_side}"] = _entry

    response = {
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "account_id": account_id,
        "is_testnet": account.is_testnet,
        "positions": positions,
        "positions_by_side": positions_by_side,      # 🚨 Fix 397
    }
    if redis:
        try:
            redis.setex(cache_key, 30, json.dumps(response))
        except Exception:
            pass
    return response


# 🚨 v110 사장님 CRITICAL: 대시보드 재설계 = 계정 전체 Binance 미체결 요약!
@router.get("/{account_id}/binance-open-orders-summary")
def get_binance_open_orders_summary(
    account_id: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_id),
) -> dict:
    """Binance 실시간 미체결 주문 요약 (계정 전체, 진입 vs 청산 vs 지정가 분류).

    사장님 대시보드 재설계 = 잔액 카드에 = 다음 4가지 표시!
      🔗 Binance 진입 예약 (reduceOnly=False, 자동 단계 LIMIT 등)
      🔒 Binance 청산 예약 (reduceOnly=True, TP/SL LIMIT 등)
      💉 사장님 지정가 (ad-hoc = strategy DB에 stage_no NULL 매칭)
      💰 총 명목 (모두 합!)
    """
    import hashlib
    import hmac
    import json as _json
    import time as _time
    import requests as _requests
    from app.core.redis_client import get_redis_client

    account = db.get(ExchangeAccount, account_id)
    if not account or account.user_id != user_id:
        raise HTTPException(404, "Exchange account not found")

    # Redis 캐시 — 🚨 Fix 392 (2026-09-23) 사장님 지시 「openOrders 캐시 30초로 늘려줘」:
    #   이 호출은 symbol 없이 전체를 받으므로 **한 번에 weight 40** 이다 (Binance USD-M).
    #   Fix 391 실측(21:43): 화면 1개가 열려 있을 때 분당 openOrders 160 = 한도 2400 의 7%
    #   (= 15초 캐시로 분당 4회). 30초로 늘리면 분당 2회 = 80 으로 절반이 된다.
    #   대가 = 미체결 주문 요약이 최대 30초 늦게 갱신된다 (주문 자체는 실시간 경로가 따로 있다).
    #   ⚖️ Fix 421 (2026-10-04) 사장님 결정 「3번 진행」 = 캐시 30초 → 60초 (분당 openOrders 약 70 → 35 weight).
    #   대가 = 미체결 주문 요약이 최대 60초 늦게 갱신 (주문·체결 자체는 실시간 경로 그대로).
    OPEN_ORDERS_CACHE_TTL_SEC = 60      # 사장님이 정한 값 (verbatim, 10/04)
    redis = None
    cache_key = f"binance:open_orders_summary:{account_id}"
    try:
        redis = get_redis_client()
        cached = redis.get(cache_key)
        if cached:
            return _json.loads(cached)
    except Exception:
        pass

    # Binance /fapi/v1/openOrders (계정 전체!)
    # 🚨 ban 가드는 try 밖에 둔다 — 아래 `except Exception` 이 넓어서 안에 두면
    #    503 이 삼켜져 `{"error": ...}` 200 으로 나간다. 호출을 막는 효과는 같지만
    #    「왜 안 나오는지」가 화면에서 사라진다.
    _guard_ip_ban("binance-open-orders-summary", bool(account.is_testnet))   # weight 40 짜리 전체 조회
    try:
        ak = decrypt_text(account.api_key_enc)
        sk = decrypt_text(account.api_secret_enc)
        base = "https://testnet.binancefuture.com" if account.is_testnet else "https://fapi.binance.com"
        ts = int(_time.time() * 1000)
        qs = f"timestamp={ts}&recvWindow=5000"
        sig = hmac.new(sk.encode(), qs.encode(), hashlib.sha256).hexdigest()
        r = _requests.get(
            f"{base}/fapi/v1/openOrders?{qs}&signature={sig}",
            headers={"X-MBX-APIKEY": ak},
            timeout=10,
        )
        _note_ip_ban(r, path="/fapi/v1/openOrders")     # 🚨 차단기 + 🔍 Fix 391 계수(symbol 없으니 weight 40)
        r.raise_for_status()
        raw_orders = r.json() or []
    except Exception as e:
        logger.warning("v110 binance open orders summary 실패 account=%s: %s", account_id, e)
        return {
            "account_id": account_id,
            "error": str(e),
            "entry_count": 0, "entry_notional": "0",
            "exit_count": 0, "exit_notional": "0",
            "adhoc_count": 0, "adhoc_notional": "0",
            "total_count": 0, "total_notional": "0",
        }

    # Order DB 조회 (adhoc 판단!)
    from app.models.order import Order
    from app.models.strategy_instance import StrategyInstance
    active_ids = db.execute(
        select(StrategyInstance.id).where(StrategyInstance.exchange_account_id == account_id)
    ).scalars().all()
    adhoc_client_ids = set()
    if active_ids:
        adhoc_orders_db = db.execute(
            select(Order.client_order_id).where(
                Order.strategy_instance_id.in_(active_ids),
                Order.stage_no.is_(None),
                Order.status.in_(["NEW", "PARTIALLY_FILLED"]),
            )
        ).scalars().all()
        adhoc_client_ids = {c for c in adhoc_orders_db if c}

    # 분류!
    entry_count = exit_count = adhoc_count = 0
    entry_notional = exit_notional = adhoc_notional = Decimal("0")
    for o in raw_orders:
        try:
            price = Decimal(str(o.get("price") or "0"))
            qty = Decimal(str(o.get("origQty") or "0"))
        except Exception:
            price = qty = Decimal("0")
        notional = price * qty
        reduce_only = o.get("reduceOnly") or False
        client_id = o.get("clientOrderId") or ""
        # 사장님 「💉 포지션 추가」 지정가 = adhoc 매칭!
        if client_id in adhoc_client_ids:
            adhoc_count += 1
            adhoc_notional += notional
        elif reduce_only:
            exit_count += 1
            exit_notional += notional
        else:
            entry_count += 1
            entry_notional += notional

    total_count = entry_count + exit_count + adhoc_count
    total_notional = entry_notional + exit_notional + adhoc_notional

    resp = {
        "account_id": account_id,
        "fetched_at": _time.time(),
        "entry_count": entry_count,
        "entry_notional": str(entry_notional.quantize(Decimal("0.01"))),
        "exit_count": exit_count,
        "exit_notional": str(exit_notional.quantize(Decimal("0.01"))),
        "adhoc_count": adhoc_count,
        "adhoc_notional": str(adhoc_notional.quantize(Decimal("0.01"))),
        "total_count": total_count,
        "total_notional": str(total_notional.quantize(Decimal("0.01"))),
    }

    if redis:
        try:
            redis.setex(cache_key, OPEN_ORDERS_CACHE_TTL_SEC, _json.dumps(resp))
        except Exception:
            pass
    return resp
