"""
Add connection_type and capability fields to bots table migration
Revision ID: 004
Revises: 003
Create Date: 2026-03-21

此迁移添加：
1. connection_type 字段 - Bot 的连接方式（websocket/webhook/api）
2. capability 字段 - Bot 的能力类型（send_only/receive_only/both）
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '004'
down_revision = '003'
branch_labels = None
depends_on = '003'


def upgrade():
    # 添加 connection_type 字段 — 连接方式：websocket（默认）、webhook、api
    op.add_column('bots',
        sa.Column('connection_type', sa.String(length=32), server_default='websocket', nullable=False)
    )

    # 添加 capability 字段 — 能力类型：send_only（仅发送）、receive_only（仅接收）、both（双向，默认）
    op.add_column('bots',
        sa.Column('capability', sa.String(length=32), server_default='both', nullable=False)
    )


def downgrade():
    # 删除字段（逆序）
    op.drop_column('bots', 'capability')
    op.drop_column('bots', 'connection_type')
