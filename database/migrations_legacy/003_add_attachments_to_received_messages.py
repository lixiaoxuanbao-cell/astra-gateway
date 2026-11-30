"""
Add attachments fields to received_messages table migration
Revision ID: 003
Revises: 002
Create Date: 2026-03-19

此迁移添加：
1. has_attachments 字段 - 标记消息是否包含附件
2. attachments 字段 - 存储附件信息的 JSONB 数组
3. 相关索引 - 优化包含附件的消息查询
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = '003'
down_revision = '002'
branch_labels = None
depends_on = '002'


def upgrade():
    # 添加 has_attachments 字段
    op.add_column('received_messages',
        sa.Column('has_attachments', sa.Boolean(), server_default='false', nullable=True)
    )

    # 添加 attachments 字段（JSONB 类型）
    op.add_column('received_messages',
        sa.Column('attachments', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=True)
    )

    # 创建索引以优化包含附件的消息查询
    op.create_index('idx_received_message_has_attachments', 'received_messages', ['has_attachments'])


def downgrade():
    # 删除索引
    op.drop_index('idx_received_message_has_attachments', table_name='received_messages')

    # 删除字段
    op.drop_column('received_messages', 'attachments')
    op.drop_column('received_messages', 'has_attachments')
