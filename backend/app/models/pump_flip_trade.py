"""PumpFlipTrade = 급등 정점 SHORT · 돌파 LONG 가상 거래 한 건 (D-148, 2026-12-01).

주문 없음(그림자). 한 행 = (종목, 방향, 진입 시각) — 열릴 때 OPEN, 닫힐 때 CLOSED.
paper_trades 와 분리한 이유: 가상 엔진이 열린 행을 source 와 무관하게 공통 청산으로 관리한다.
서비스: app/services/pump_flip.py / 워커: app/workers/pump_flip_worker.py
"""
from datetime import datetime
from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, DateTime, Numeric, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PumpFlipTrade(Base):
    __tablename__ = "pump_flip_trades"
    __table_args__ = (UniqueConstraint("mode", "symbol", "side", "entry_ts", name="uq_pumpflip_mode_entry"),)   # Fix 509 (alembic 0044)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    mode: Mapped[str] = mapped_column(String(8), nullable=False, default="shadow")   # shadow = 4H · shadow1h · shadow1d (Fix 509)
    symbol: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    side: Mapped[str] = mapped_column(String(5), nullable=False)                    # SHORT / LONG
    signal_ts: Mapped[int] = mapped_column(BigInteger, nullable=False)               # 정점 신호 4H 봉 open(ms)
    entry_ts: Mapped[int] = mapped_column(BigInteger, nullable=False)                # 진입 시각(ms) = 진입 4H 봉 마감
    entry_price: Mapped[Decimal] = mapped_column(Numeric(24, 10), nullable=False)
    sl_price: Mapped[Decimal] = mapped_column(Numeric(24, 10), nullable=False)
    tp_price: Mapped[Decimal] = mapped_column(Numeric(24, 10), nullable=False)
    hi7: Mapped[Decimal | None] = mapped_column(Numeric(24, 10), nullable=True)
    prior_pump: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    status: Mapped[str] = mapped_column(String(6), nullable=False, default="OPEN", index=True)   # OPEN / CLOSED
    exit_price: Mapped[Decimal | None] = mapped_column(Numeric(24, 10), nullable=True)
    exit_reason: Mapped[str | None] = mapped_column(String(10), nullable=True)      # 손절 / 익절 / 기한
    roi_pct: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)   # 레버리지·수수료 반영 증거금 대비 %
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(),
                                                 nullable=False)
