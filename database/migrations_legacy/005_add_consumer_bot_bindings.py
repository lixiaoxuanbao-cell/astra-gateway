"""
Add consumer_bot_bindings table migration
Revision ID: 005
Revises: 004
Create Date: 2026-03-21

此迁移添加：
1. consumer_bot_bindings 表 - 存储消费者与 Bot 的会话绑定关系
   - 支持 p2p/group 会话类型
   - 支持默认会话标记
   - 三字段联合唯一约束 (consumer_id, bot_id, chat_id)
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '005'
down_revision = '004'
branch_labels = None
depends_on = '004'


def upgrade():
    # 创建 consumer_bot_bindings 表
    op.create_table('consumer_bot_bindings',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('consumer_id', sa.String(length=64), nullable=False),
        sa.Column('bot_id', sa.String(length=64), nullable=False),
        sa.Column('chat_id', sa.String(length=128), nullable=False),
        sa.Column('chat_type', sa.String(length=16), server_default='group', nullable=True),  # p2p/group
        sa.Column('is_default', sa.Boolean(), server_default='false', nullable=True),  # 该消费者的默认会话
        sa.Column('status', sa.String(length=16), server_default='active', nullable=True),  # active/inactive

        # 审计信息
        sa.Column('created_at', sa.TIMESTAMP(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=True),
        sa.Column('updated_at', sa.TIMESTAMP(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=True),

        sa.PrimaryKeyConstraint('id'),
        sa.ForeignKeyConstraint(['consumer_id'], ['consumers.consumer_id']),
        sa.ForeignKeyConstraint(['bot_id'], ['bots.bot_id']),
        sa.UniqueConstraint('consumer_id', 'bot_id', 'chat_id', name='uq_cbb_consumer_bot_chat'),
    )

    # 创建索引
    op.create_index('idx_cbb_consumer', 'consumer_bot_bindings', ['consumer_id'])
    op.create_index('idx_cbb_bot', 'consumer_bot_bindings', ['bot_id'])

    # 部分索引：快速查找消费者的默认会话
    op.create_index(
        'idx_cbb_default',
        'consumer_bot_bindings',
        ['consumer_id', 'is_default'],
        postgresql_where=sa.text('is_default = true'),
    )


def downgrade():
    # 删除索引
    op.drop_index('idx_cbb_default', table_name='consumer_bot_bindings')
    op.drop_index('idx_cbb_bot', table_name='consumer_bot_bindings')
    op.drop_index('idx_cbb_consumer', table_name='consumer_bot_bindings')

    # 删除表
    op.drop_table('consumer_bot_bindings')
