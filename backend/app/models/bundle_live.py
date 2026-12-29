"""🧺 Fix 603 분산 묶음 — 켠 동안의 기록(BundleRun) · 하루 목표(BundleDay) · 주문(BundleOrder).

판정 = app/services/bundle_logics.py · 주문 만들기 = app/services/bundle_live.py · 실행 = app/workers/bundle_live_worker.py
"""
from datetime import datetime
from decimal import Decimal

from sqlalchemy import JSON, BigInteger, DateTime, Integer, Numeric, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

PK = BigInteger().with_variant(Integer, "sqlite")


class BundleRun(Base):
    """한 번 켠 것. stop_reason 이 있고 stopped_at 이 없으면 = 정리(모두 청산)하는 중."""
    __tablename__ = "bundle_runs"
    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    start_equity: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    income_ts: Mapped[int] = mapped_column(BigInteger, nullable=False)                       # 여기까지(ms, 포함 안 함) 더했다
    realized: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False, default=0)      # 켠 뒤 실현 손익+수수료+펀딩비
    unrealized: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False, default=0)
    checked_at: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    stop_reason: Mapped[str | None] = mapped_column(String(60), nullable=True)
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)


class BundleDay(Base):
    """하루 한 줄. weights = 오늘 시가의 목표 순비중(배수 1) · status = SHADOW(계산만) → CLOSING(줄이는 주문을 만듦) → ORDERED(늘리는 주문까지 만듦)."""
    __tablename__ = "bundle_days"
    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    day: Mapped[int] = mapped_column(Integer, nullable=False, unique=True)                    # 1970-01-01 부터 날 수(UTC)
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    run_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    base: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)               # 주문 크기의 기준 금액
    weights: Mapped[dict] = mapped_column(JSON, nullable=False)
    opens: Mapped[dict] = mapped_column(JSON, nullable=False)                                 # 목표가 있는 종목의 오늘 시가
    info: Mapped[dict] = mapped_column(JSON, nullable=False)
    paper_ret: Mapped[Decimal | None] = mapped_column(Numeric(12, 8), nullable=True)          # 이 날의 가상 수익률(다음 날 채움)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class BundleOrder(Base):
    """status = PENDING(아직 안 보냄) → SENT(보냄 · 결과 모름) → DONE(체결) | REJECTED | LOST(거래소에 없음) | EXPIRED(못 보내 버림 — 다시 계산) · ADJ(거래소에서 줄어든 것 반영)."""
    __tablename__ = "bundle_orders"
    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    account_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    day: Mapped[int] = mapped_column(Integer, nullable=False)
    symbol: Mapped[str] = mapped_column(String(30), nullable=False)
    side: Mapped[str] = mapped_column(String(5), nullable=False)                              # 포지션 방향 LONG | SHORT
    action: Mapped[str] = mapped_column(String(5), nullable=False)                            # OPEN | CLOSE
    qty: Mapped[Decimal] = mapped_column(Numeric(30, 10), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, index=True)
    client_order_id: Mapped[str | None] = mapped_column(String(36), nullable=True, unique=True)
    sent_at: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    filled: Mapped[Decimal] = mapped_column(Numeric(30, 10), nullable=False, default=0)
    avg_price: Mapped[Decimal | None] = mapped_column(Numeric(24, 10), nullable=True)
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
