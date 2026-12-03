"""pump_flip_trades 유니크 키에 mode 포함 — Fix 509 1시간봉·일봉 그림자 가족 (2026-12-03)

shadow(4H) · shadow1h · shadow1d 가 같은 종목·방향·진입 시각에 들어가도 서로 막지 않게.
기존 행은 전부 mode=shadow 라 새 키로 바꿔도 충돌 없음. 행 수 ≈ 수십.

Revision ID: 0044_pump_flip_tf
Revises: 0043_pump_flip_trades
"""
from alembic import op

revision = '0044_pump_flip_tf'
down_revision = '0043_pump_flip_trades'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint('uq_pumpflip_entry', 'pump_flip_trades', type_='unique')
    op.create_unique_constraint('uq_pumpflip_mode_entry', 'pump_flip_trades', ['mode', 'symbol', 'side', 'entry_ts'])


def downgrade() -> None:
    # 1시간봉·일봉 행이 4H 행과 키가 겹치면 되돌리기 전에 지워야 한다(그림자 기록뿐)
    op.drop_constraint('uq_pumpflip_mode_entry', 'pump_flip_trades', type_='unique')
    op.create_unique_constraint('uq_pumpflip_entry', 'pump_flip_trades', ['symbol', 'side', 'entry_ts'])
