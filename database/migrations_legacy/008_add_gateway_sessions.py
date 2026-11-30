"""
Add gateway_sessions table and expand existing models for routing.
Revision ID: 008
Revises: 007
Create Date: 2026-03-24

此迁移包含：
1. 创建 gateway_sessions 表 (Task 1B)
2. received_messages 增加 parent_id, chat_type, sender_name, channel_code, session_id (Task 1D)
3. consumers 增加 is_default (Task 1F)
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '008'
down_revision = '007'
branch_labels = None
depends_on = '007'


def upgrade():
    # 1. 创建 gateway_sessions 表
    op.create_table('gateway_sessions',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('session_id', sa.String(length=64), nullable=False),
        sa.Column('bot_id', sa.String(length=64), nullable=False),
        sa.Column('channel_code', sa.Integer(), nullable=False),
        sa.Column('chat_id', sa.String(length=128), nullable=True),
        sa.Column('chat_type', sa.String(length=32), nullable=True),
        sa.Column('consumer_id', sa.String(length=64), nullable=True),
        sa.Column('consumer_session_id', sa.String(length=128), nullable=True),
        sa.Column('status', sa.String(length=16), server_default='active', nullable=False),
        sa.Column('ttl_minutes', sa.Integer(), server_default='60', nullable=False),
        sa.Column('created_at', sa.DateTime(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=True),
        sa.Column('last_active_at', sa.DateTime(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=True),

        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('session_id'),
        sa.ForeignKeyConstraint(['consumer_id'], ['consumers.consumer_id']),
        sa.ForeignKeyConstraint(['bot_id'], ['bots.bot_id']),
    )
    op.create_index('idx_gw_sess_id', 'gateway_sessions', ['session_id'])
    op.create_index('idx_gw_sess_bot_chat', 'gateway_sessions', ['bot_id', 'chat_id'])
    op.create_index('idx_gw_sess_consumer_status', 'gateway_sessions', ['consumer_id', 'status'])

    # 2. received_messages 增加 5 个字段
    op.add_column('received_messages', sa.Column('parent_id', sa.String(length=128), nullable=True))
    op.add_column('received_messages', sa.Column('chat_type', sa.String(length=32), nullable=True))
    op.add_column('received_messages', sa.Column('sender_name', sa.String(length=128), nullable=True))
    op.add_column('received_messages', sa.Column('channel_code', sa.Integer(), nullable=True))
    op.add_column('received_messages', sa.Column('session_id', sa.String(length=128), nullable=True))

    op.create_index('idx_received_msg_session', 'received_messages', ['session_id'])

    # 3. consumers 增加 is_default 字段
    op.add_column('consumers', sa.Column('is_default', sa.Boolean(), server_default='false', nullable=False))
    op.create_index('idx_consumer_default', 'consumers', ['is_default'])


def downgrade():
    # 3. 删除 consumers 字段
    op.drop_index('idx_consumer_default', table_name='consumers')
    op.drop_column('consumers', 'is_default')

    # 2. 删除 received_messages 字段
    op.drop_index('idx_received_msg_session', table_name='received_messages')
    op.drop_column('received_messages', 'session_id')
    op.drop_column('received_messages', 'channel_code')
    op.drop_column('received_messages', 'sender_name')
    op.drop_column('received_messages', 'chat_type')
    op.drop_column('received_messages', 'parent_id')

    # 1. 删除 gateway_sessions 表
    op.drop_index('idx_gw_sess_consumer_status', table_name='gateway_sessions')
    op.drop_index('idx_gw_sess_bot_chat', table_name='gateway_sessions')
    op.drop_index('idx_gw_sess_id', table_name='gateway_sessions')
    op.drop_table('gateway_sessions')
