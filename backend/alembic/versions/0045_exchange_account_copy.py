"""exchange_accounts 복제 설정 칸 — 다계정 2단계 (2026-12-09)

copy_enabled(기본 false) · copy_capital_ratio(NULL = 비율 미정 = 복제 안 함) · label(화면 이름).
2단계는 칸만 만든다 — 3단계(복제 주문) 전에는 어떤 주문 경로도 이 칸을 읽지 않는다.
기존 행은 전부 copy_enabled=false 로 채워진다(동작 무변경).

Revision ID: 0045_exchange_account_copy
Revises: 0044_pump_flip_tf
"""
import sqlalchemy as sa
from alembic import op

revision = '0045_exchange_account_copy'
down_revision = '0044_pump_flip_tf'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('exchange_accounts', sa.Column('copy_enabled', sa.Boolean(), nullable=False,
                                                 server_default=sa.text('false')))
    op.add_column('exchange_accounts', sa.Column('copy_capital_ratio', sa.Numeric(8, 4), nullable=True))
    op.add_column('exchange_accounts', sa.Column('label', sa.String(40), nullable=True))


def downgrade() -> None:
    op.drop_column('exchange_accounts', 'label')
    op.drop_column('exchange_accounts', 'copy_capital_ratio')
    op.drop_column('exchange_accounts', 'copy_enabled')
