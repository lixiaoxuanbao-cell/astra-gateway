"""
Add bots and bot_chats tables migration
Revision ID: 002
Revises: 001
Create Date: 2026-03-04

此迁移添加：
1. bots 表 - 存储多 Bot 配置和凭证
2. bot_chats 表 - 存储 Bot 与聊天会话的关联关系
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = '002'
down_revision = '001'
branch_labels = None
depends_on = '001'


def upgrade():
    # 创建 bots 表
    op.create_table('bots',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('bot_id', sa.String(length=64), nullable=False),
        sa.Column('consumer_id', sa.String(length=64), nullable=True),
        sa.Column('channel', sa.String(length=32), nullable=False, server_default='feishu'),
        sa.Column('app_id', sa.String(length=128), nullable=False),
        sa.Column('app_secret_encrypted', sa.String(length=512), nullable=False),

        # Bot 配置
        sa.Column('name', sa.String(length=128), nullable=True),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('status', sa.String(length=16), server_default='active', nullable=True),
        sa.Column('metadata', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=True),

        # 审计信息
        sa.Column('created_at', sa.TIMESTAMP(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=True),
        sa.Column('updated_at', sa.TIMESTAMP(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=True),
        sa.Column('last_used_at', sa.TIMESTAMP(), nullable=True),
        sa.Column('created_by', sa.String(length=64), nullable=True),

        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('bot_id'),
        sa.ForeignKeyConstraint(['consumer_id'], ['consumers.consumer_id'], )
    )

    # 创建索引
    op.create_index('idx_bots_bot_id', 'bots', ['bot_id'])
    op.create_index('idx_bots_consumer_id', 'bots', ['consumer_id'])
    op.create_index('idx_bots_channel', 'bots', ['channel'])
    op.create_index('idx_bots_status', 'bots', ['status'])

    # 创建 bot_chats 表
    op.create_table('bot_chats',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('bot_id', sa.String(length=64), nullable=False),
        sa.Column('chat_id', sa.String(length=128), nullable=False),
        sa.Column('chat_name', sa.String(length=256), nullable=True),
        sa.Column('chat_type', sa.String(length=32), nullable=True),  # group, private, etc.

        # 关联项目（用于路由）
        sa.Column('projects', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=True),

        # 状态
        sa.Column('is_active', sa.Boolean(), server_default='true', nullable=True),
        sa.Column('is_default', sa.Boolean(), server_default='false', nullable=True),
        sa.Column('metadata', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=True),

        # 审计信息
        sa.Column('created_at', sa.TIMESTAMP(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=True),
        sa.Column('updated_at', sa.TIMESTAMP(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=True),
        sa.Column('last_message_at', sa.TIMESTAMP(), nullable=True),

        sa.PrimaryKeyConstraint('id'),
        sa.ForeignKeyConstraint(['bot_id'], ['bots.bot_id'], )
    )

    # 创建索引
    op.create_index('idx_bot_chats_bot_id', 'bot_chats', ['bot_id'])
    op.create_index('idx_bot_chats_chat_id', 'bot_chats', ['chat_id'])
    op.create_index('idx_bot_chats_is_active', 'bot_chats', ['is_active'])
    op.create_index('idx_bot_chats_is_default', 'bot_chats', ['is_default'])


def downgrade():
    # 删除 bot_chats 表
    op.drop_index('idx_bot_chats_is_default', table_name='bot_chats')
    op.drop_index('idx_bot_chats_is_active', table_name='bot_chats')
    op.drop_index('idx_bot_chats_chat_id', table_name='bot_chats')
    op.drop_index('idx_bot_chats_bot_id', table_name='bot_chats')
    op.drop_table('bot_chats')

    # 删除 bots 表
    op.drop_index('idx_bots_status', table_name='bots')
    op.drop_index('idx_bots_channel', table_name='bots')
    op.drop_index('idx_bots_consumer_id', table_name='bots')
    op.drop_index('idx_bots_bot_id', table_name='bots')
    op.drop_table('bots')
