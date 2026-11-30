"""
DROP consumer_bot_bindings table and update all references.
Revision ID: 012
Revises: 011
Create Date: 2026-03-26

此迁移包含：
1. DROP consumer_bot_bindings 表（功能已整合到 GatewaySession）
2. 移除 models/__init__.py 中的 ConsumerBotBinding 导出
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '012'
down_revision = '011'
branch_labels = None
depends_on = '011'


def upgrade():
    # DROP consumer_bot_bindings 表
    op.execute("DROP TABLE IF EXISTS consumer_bot_bindings CASCADE")

    # 记录日志
    op.execute("DO $$ BEGIN RAISE NOTICE 'consumer_bot_bindings table dropped'; END $$;")


def downgrade():
    # 回滚：重建 consumer_bot_bindings 表（用于紧急回滚）
    op.create_table('consumer_bot_bindings',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('consumer_id', sa.String(length=64), nullable=False),
        sa.Column('bot_id', sa.String(length=64), nullable=False),
        sa.Column('chat_id', sa.String(length=128), nullable=True),
        sa.Column('chat_type', sa.String(length=32), nullable=True),
        sa.Column('is_default', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('status', sa.String(length=16), server_default='active', nullable=False),
        sa.Column('created_at', sa.TIMESTAMP(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=True),
        sa.Column('updated_at', sa.TIMESTAMP(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('consumer_id', 'bot_id', 'chat_id', name='uq_consumer_bot_chat')
    )

    # 创建索引
    op.create_index('ix_consumer_bot_bindings_consumer_id', 'consumer_bot_bindings', ['consumer_id'])
    op.create_index('ix_consumer_bot_bindings_bot_id', 'consumer_bot_bindings', ['bot_id'])
    op.create_index('ix_consumer_bot_bindings_chat_id', 'consumer_bot_bindings', ['chat_id'])
    op.create_index('ix_consumer_bot_bindings_is_default', 'consumer_bot_bindings', ['is_default'])
    op.create_index('ix_consumer_bot_bindings_status', 'consumer_bot_bindings', ['status'])
