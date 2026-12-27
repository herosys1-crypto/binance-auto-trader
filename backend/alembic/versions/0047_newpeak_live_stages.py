"""newpeak_live_stages — 새 최고점 사다리 SHORT 실주문 단계 (Fix 599, 2026-12-27)

새 표 하나만 만든다. 기존 표는 바꾸지 않는다.

Revision ID: 0047_newpeak_live_stages
Revises: 0046_strategy_copy_parent
"""
from alembic import op
import sqlalchemy as sa

revision = '0047_newpeak_live_stages'
down_revision = '0046_strategy_copy_parent'
branch_labels = None
depends_on = None

P = sa.Numeric(24, 10)


def upgrade() -> None:
    op.create_table(
        'newpeak_live_stages',
        sa.Column('id', sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column('symbol', sa.String(30), nullable=False),
        sa.Column('signal_ts', sa.BigInteger(), nullable=False),
        sa.Column('stage', sa.Integer(), nullable=False),
        sa.Column('usdt', sa.Numeric(18, 4), nullable=False),
        sa.Column('status', sa.String(10), nullable=False),
        sa.Column('ref', P, nullable=False),
        sa.Column('sig_bar', sa.BigInteger(), nullable=False),
        sa.Column('signal_price', P, nullable=False),
        sa.Column('trigger_price', P, nullable=False),
        sa.Column('edited', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('expires_at', sa.BigInteger(), nullable=False),
        sa.Column('retry_at', sa.BigInteger(), nullable=True),
        sa.Column('instance_id', sa.BigInteger(), nullable=True),
        sa.Column('sent_at', sa.BigInteger(), nullable=True),
        sa.Column('qty0', sa.Numeric(30, 10), nullable=True),
        sa.Column('entry_price', P, nullable=True),
        sa.Column('entry_ts', sa.BigInteger(), nullable=True),
        sa.Column('exit_ts', sa.BigInteger(), nullable=True),
        sa.Column('pnl', sa.Numeric(18, 4), nullable=True),
        sa.Column('exit_reason', sa.String(20), nullable=True),
        sa.Column('note', sa.String(200), nullable=True),
        sa.Column('over', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint('symbol', 'signal_ts', 'stage', name='uq_newpeak_live_stage'),
    )
    for c in ('symbol', 'status', 'instance_id', 'over'):
        op.create_index(f'ix_newpeak_live_stages_{c}', 'newpeak_live_stages', [c])


def downgrade() -> None:
    op.drop_table('newpeak_live_stages')
