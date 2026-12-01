"""pump_flip_trades — 급등 정점 SHORT · 돌파 LONG 가상 거래 (D-148, 2026-12-01)

주문 없음(그림자). 예상 ≈ 하루 0~5행.

Revision ID: 0043_pump_flip_trades
Revises: 0042_si_entry_signal
"""
from alembic import op
import sqlalchemy as sa

revision = '0043_pump_flip_trades'
down_revision = '0042_si_entry_signal'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'pump_flip_trades',
        sa.Column('id', sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column('mode', sa.String(length=8), nullable=False, server_default='shadow'),
        sa.Column('symbol', sa.String(length=30), nullable=False),
        sa.Column('side', sa.String(length=5), nullable=False),
        sa.Column('signal_ts', sa.BigInteger(), nullable=False),
        sa.Column('entry_ts', sa.BigInteger(), nullable=False),
        sa.Column('entry_price', sa.Numeric(24, 10), nullable=False),
        sa.Column('sl_price', sa.Numeric(24, 10), nullable=False),
        sa.Column('tp_price', sa.Numeric(24, 10), nullable=False),
        sa.Column('hi7', sa.Numeric(24, 10), nullable=True),
        sa.Column('prior_pump', sa.Boolean(), nullable=True),
        sa.Column('status', sa.String(length=6), nullable=False, server_default='OPEN'),
        sa.Column('exit_price', sa.Numeric(24, 10), nullable=True),
        sa.Column('exit_reason', sa.String(length=10), nullable=True),
        sa.Column('roi_pct', sa.Numeric(10, 4), nullable=True),
        sa.Column('opened_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint('symbol', 'side', 'entry_ts', name='uq_pumpflip_entry'),
    )
    op.create_index('ix_pump_flip_trades_symbol', 'pump_flip_trades', ['symbol'])
    op.create_index('ix_pump_flip_trades_status', 'pump_flip_trades', ['status'])
    op.create_index('ix_pump_flip_trades_opened_at', 'pump_flip_trades', ['opened_at'])


def downgrade() -> None:
    op.drop_table('pump_flip_trades')
