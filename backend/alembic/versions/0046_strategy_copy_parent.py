"""strategy_instances.copy_parent_id — 다계정 3b 복제 자식 (2026-12-09)

주 계정 자동 전략이 1단계 진입할 때 서브계정에 만든 「복제 자식」이 부모를 가리킨다.
NULL = 보통 전략(기존 행 전부). 같은 부모·같은 계정 자식은 하나뿐(유일 색인 = 중복 복제 방지).

Revision ID: 0046_strategy_copy_parent
Revises: 0045_exchange_account_copy
"""
import sqlalchemy as sa
from alembic import op

revision = '0046_strategy_copy_parent'
down_revision = '0045_exchange_account_copy'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # FK 없음(일부러): 부모가 지워져도 자식 표시가 남아야 주 계정 집계(copy_parent_id IS NULL)에 섞이지 않는다.
    op.add_column('strategy_instances', sa.Column('copy_parent_id', sa.Integer(), nullable=True))
    op.create_index('ix_strategy_instances_copy_parent_id', 'strategy_instances', ['copy_parent_id'])
    op.create_index('uq_strategy_copy_parent_account', 'strategy_instances',
                    ['copy_parent_id', 'exchange_account_id'], unique=True,
                    postgresql_where=sa.text('copy_parent_id IS NOT NULL'))


def downgrade() -> None:
    op.drop_index('uq_strategy_copy_parent_account', table_name='strategy_instances')
    op.drop_index('ix_strategy_instances_copy_parent_id', table_name='strategy_instances')
    op.drop_column('strategy_instances', 'copy_parent_id')
