"""
Add can_capture_session to consumers
Revision ID: 010
Revises: 009
Create Date: 2026-03-25

此迁移包含：
1. 为 consumers 表添加 can_capture_session 字段
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '010'
down_revision = '009'
branch_labels = None
depends_on = '009'


def upgrade():
    # 添加 can_capture_session 字段
    op.add_column('consumers', sa.Column('can_capture_session', sa.Boolean(), server_default='false', nullable=False))
    # 创建索引
    op.create_index('idx_consumers_can_capture_session', 'consumers', ['can_capture_session'])


def downgrade():
    # 删除索引
    op.drop_index('idx_consumers_can_capture_session', table_name='consumers')
    # 删除字段
    op.drop_column('consumers', 'can_capture_session')
