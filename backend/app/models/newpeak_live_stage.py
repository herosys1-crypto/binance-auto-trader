"""NewpeakLiveStage = 새 최고점 사다리 SHORT 실주문의 단계 하나 (Fix 599 · 2026-12-27).

한 순환 = (symbol, signal_ts). 한 행 = 그 순환의 한 단계 — 기다리는 진입가(고칠 수 있음)부터 청산 손익까지.
판정 = app/services/newpeak_live.py · 주문 = app/workers/newpeak_live_worker.py
"""
from datetime import datetime
from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, DateTime, Integer, Numeric, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class NewpeakLiveStage(Base):
    __tablename__ = "newpeak_live_stages"
    __table_args__ = (UniqueConstraint("symbol", "signal_ts", "stage", name="uq_newpeak_live_stage"),)

    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    signal_ts: Mapped[int] = mapped_column(BigInteger, nullable=False)              # 순환 = 첫 신호 4시간봉 시작(ms)
    stage: Mapped[int] = mapped_column(Integer, nullable=False)                     # 1~4
    usdt: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)           # 이 단계에 새로 넣는 증거금(1배)
    status: Mapped[str] = mapped_column(String(10), nullable=False, index=True)     # WAIT SENT OPEN CLOSED EXPIRED UNKNOWN
    ref: Mapped[Decimal] = mapped_column(Numeric(24, 10), nullable=False)           # 이보다 높아야 다음 「새 최고점」
    sig_bar: Mapped[int] = mapped_column(BigInteger, nullable=False)                # 이 단계 신호가 난 4시간봉 시작(ms)
    signal_price: Mapped[Decimal] = mapped_column(Numeric(24, 10), nullable=False)
    trigger_price: Mapped[Decimal] = mapped_column(Numeric(24, 10), nullable=False) # 이 값 이상이면 진입
    edited: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)    # 사람이 정한 진입가
    expires_at: Mapped[int] = mapped_column(BigInteger, nullable=False)             # ms
    retry_at: Mapped[int | None] = mapped_column(BigInteger, nullable=True)         # 거절 뒤 이때부터 다시
    instance_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    sent_at: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    qty0: Mapped[Decimal | None] = mapped_column(Numeric(30, 10), nullable=True)    # 추가 주문 직전 거래소 수량
    entry_price: Mapped[Decimal | None] = mapped_column(Numeric(24, 10), nullable=True)
    entry_ts: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    exit_ts: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    pnl: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)      # 한 포지션의 손익을 금액 비율로 나눈 몫
    exit_reason: Mapped[str | None] = mapped_column(String(20), nullable=True)
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)
    over: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)   # 순환이 끝났나(모든 행 같은 값)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
