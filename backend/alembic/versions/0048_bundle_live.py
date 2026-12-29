"""bundle_runs · bundle_days · bundle_orders — 분산 묶음 실주문 (Fix 603, 2026-12-30)

새 표 셋만 만든다. 기존 표는 바꾸지 않는다.

Revision ID: 0048_bundle_live
Revises: 0047_newpeak_live_stages
"""
from alembic import op
import sqlalchemy as sa

revision = '0048_bundle_live'
down_revision = '0047_newpeak_live_stages'
branch_labels = None
depends_on = None

ID = lambda: sa.Column('id', sa.BigInteger(), primary_key=True, autoincrement=True)      # noqa: E731
NOW = lambda n: sa.Column(n, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)      # noqa: E731
USD = sa.Numeric(20, 6)
QTY = sa.Numeric(30, 10)


def upgrade() -> None:
    op.create_table(
        'bundle_runs', ID(),
        sa.Column('account_id', sa.BigInteger(), nullable=False),
        NOW('started_at'),
        sa.Column('start_equity', USD, nullable=False),
        sa.Column('income_ts', sa.BigInteger(), nullable=False),
        sa.Column('realized', USD, nullable=False, server_default='0'),
        sa.Column('unrealized', USD, nullable=False, server_default='0'),
        sa.Column('checked_at', sa.BigInteger(), nullable=True),
        sa.Column('stop_reason', sa.String(60), nullable=True),
        sa.Column('stopped_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        'bundle_days', ID(),
        sa.Column('day', sa.Integer(), nullable=False, unique=True),
        sa.Column('status', sa.String(10), nullable=False),
        sa.Column('run_id', sa.BigInteger(), nullable=True),
        sa.Column('base', USD, nullable=True),
        sa.Column('weights', sa.JSON(), nullable=False),
        sa.Column('opens', sa.JSON(), nullable=False),
        sa.Column('info', sa.JSON(), nullable=False),
        sa.Column('paper_ret', sa.Numeric(12, 8), nullable=True),
        NOW('created_at'),
    )
    op.create_table(
        'bundle_orders', ID(),
        sa.Column('run_id', sa.BigInteger(), nullable=False),
        sa.Column('account_id', sa.BigInteger(), nullable=False),
        sa.Column('day', sa.Integer(), nullable=False),
        sa.Column('symbol', sa.String(30), nullable=False),
        sa.Column('side', sa.String(5), nullable=False),
        sa.Column('action', sa.String(5), nullable=False),
        sa.Column('qty', QTY, nullable=False),
        sa.Column('status', sa.String(10), nullable=False),
        sa.Column('client_order_id', sa.String(36), nullable=True, unique=True),
        sa.Column('sent_at', sa.BigInteger(), nullable=True),
        sa.Column('filled', QTY, nullable=False, server_default='0'),
        sa.Column('avg_price', sa.Numeric(24, 10), nullable=True),
        sa.Column('note', sa.String(200), nullable=True),
        NOW('created_at'),
    )
    for t, c in (('bundle_runs', 'account_id'), ('bundle_runs', 'stopped_at'), ('bundle_orders', 'run_id'), ('bundle_orders', 'account_id'), ('bundle_orders', 'status')):
        op.create_index(f'ix_{t}_{c}', t, [c])


def downgrade() -> None:
    for t in ('bundle_orders', 'bundle_days', 'bundle_runs'):
        op.drop_table(t)
