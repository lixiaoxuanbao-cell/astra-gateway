"""
Initial database schema migration
Revision ID: 001
Revises:
Create Date: 2026-03-02 19:57:00.000000
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = '001'
down_revision = None
branch_labels = None
depends_on = None

def upgrade():
    # 消费端注册表
    op.create_table('consumers',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('consumer_id', sa.String(length=64), nullable=False),
        sa.Column('name', sa.String(length=128), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('type', sa.String(length=32), nullable=False),
        sa.Column('status', sa.String(length=16), server_default='active', nullable=True),
        sa.Column('api_key', sa.String(length=128), nullable=False),
        sa.Column('api_secret', sa.String(length=256), nullable=False),
        sa.Column('webhook_url', sa.Text(), nullable=True),
        sa.Column('owner_name', sa.String(length=64), nullable=True),
        sa.Column('owner_email', sa.String(length=128), nullable=True),
        sa.Column('contact_info', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('allowed_bots', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=True),
        sa.Column('permissions', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=True),
        sa.Column('rate_limit', sa.Integer(), server_default='100', nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=True),
        sa.Column('updated_at', sa.TIMESTAMP(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=True),
        sa.Column('last_accessed_at', sa.TIMESTAMP(), nullable=True),
        sa.Column('created_by', sa.String(length=64), nullable=True),
        sa.Column('metadata', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('consumer_id'),
        sa.UniqueConstraint('api_key')
    )

    # 创建索引
    op.create_index('idx_consumers_status', 'consumers', ['status'])
    op.create_index('idx_consumers_type', 'consumers', ['type'])
    op.create_index('idx_consumers_created_at', 'consumers', ['created_at'])

    # 消息记录表
    op.create_table('messages',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('message_id', sa.String(length=128), nullable=False),
        sa.Column('consumer_id', sa.String(length=64), nullable=False),
        sa.Column('bot_id', sa.String(length=32), nullable=False),
        sa.Column('message_type', sa.String(length=16), nullable=False),
        sa.Column('content', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('raw_content', sa.Text(), nullable=True),
        sa.Column('sender_id', sa.String(length=64), nullable=True),
        sa.Column('chat_id', sa.String(length=128), nullable=True),
        sa.Column('thread_id', sa.String(length=128), nullable=True),
        sa.Column('status', sa.String(length=16), server_default='pending', nullable=True),
        sa.Column('retry_count', sa.Integer(), server_default='0', nullable=True),
        sa.Column('max_retries', sa.Integer(), server_default='3', nullable=True),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=True),
        sa.Column('sent_at', sa.TIMESTAMP(), nullable=True),
        sa.Column('delivered_at', sa.TIMESTAMP(), nullable=True),
        sa.Column('ip_address', postgresql.INET(), nullable=True),
        sa.Column('user_agent', sa.Text(), nullable=True),
        sa.Column('request_id', sa.String(length=64), nullable=True),
        sa.ForeignKeyConstraint(['consumer_id'], ['consumers.consumer_id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('message_id')
    )

    # 创建索引
    op.create_index('idx_messages_consumer_id', 'messages', ['consumer_id'])
    op.create_index('idx_messages_bot_id', 'messages', ['bot_id'])
    op.create_index('idx_messages_status', 'messages', ['status'])
    op.create_index('idx_messages_created_at', 'messages', ['created_at'])
    op.create_index('idx_messages_sent_at', 'messages', ['sent_at'])

    # 系统配置表
    op.create_table('system_configs',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('config_key', sa.String(length=128), nullable=False),
        sa.Column('config_value', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('is_encrypted', sa.Boolean(), server_default='false', nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=True),
        sa.Column('updated_at', sa.TIMESTAMP(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=True),
        sa.Column('updated_by', sa.String(length=64), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('config_key')
    )

    # 创建索引
    op.create_index('idx_system_configs_key', 'system_configs', ['config_key'])

    # 审计日志表
    op.create_table('audit_logs',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('log_id', sa.String(length=64), nullable=False),
        sa.Column('consumer_id', sa.String(length=64), nullable=True),
        sa.Column('action', sa.String(length=64), nullable=False),
        sa.Column('resource_type', sa.String(length=32), nullable=True),
        sa.Column('resource_id', sa.String(length=128), nullable=True),
        sa.Column('action_details', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('old_values', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('new_values', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('ip_address', postgresql.INET(), nullable=True),
        sa.Column('user_agent', sa.Text(), nullable=True),
        sa.Column('request_id', sa.String(length=64), nullable=True),
        sa.Column('session_id', sa.String(length=128), nullable=True),
        sa.Column('status', sa.String(length=16), server_default='success', nullable=True),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('log_id')
    )

    # 创建索引
    op.create_index('idx_audit_logs_consumer_id', 'audit_logs', ['consumer_id'])
    op.create_index('idx_audit_logs_action', 'audit_logs', ['action'])
    op.create_index('idx_audit_logs_created_at', 'audit_logs', ['created_at'])
    op.create_index('idx_audit_logs_status', 'audit_logs', ['status'])

    # 通知记录表
    op.create_table('notifications',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('notification_id', sa.String(length=64), nullable=False),
        sa.Column('consumer_id', sa.String(length=64), nullable=False),
        sa.Column('notification_type', sa.String(length=32), nullable=False),
        sa.Column('title', sa.String(length=256), nullable=False),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('severity', sa.String(length=16), server_default='info', nullable=True),
        sa.Column('status', sa.String(length=16), server_default='pending', nullable=True),
        sa.Column('sent_at', sa.TIMESTAMP(), nullable=True),
        sa.Column('read_at', sa.TIMESTAMP(), nullable=True),
        sa.Column('email_sent', sa.Boolean(), server_default='false', nullable=True),
        sa.Column('webhook_sent', sa.Boolean(), server_default='false', nullable=True),
        sa.Column('in_app_sent', sa.Boolean(), server_default='true', nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=True),
        sa.ForeignKeyConstraint(['consumer_id'], ['consumers.consumer_id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('notification_id')
    )

    # 创建索引
    op.create_index('idx_notifications_consumer_id', 'notifications', ['consumer_id'])
    op.create_index('idx_notifications_status', 'notifications', ['status'])
    op.create_index('idx_notifications_severity', 'notifications', ['severity'])
    op.create_index('idx_notifications_created_at', 'notifications', ['created_at'])

def downgrade():
    # 删除表（按依赖顺序）
    op.drop_index('idx_notifications_created_at', table_name='notifications')
    op.drop_index('idx_notifications_severity', table_name='notifications')
    op.drop_index('idx_notifications_status', table_name='notifications')
    op.drop_index('idx_notifications_consumer_id', table_name='notifications')
    op.drop_table('notifications')

    op.drop_index('idx_audit_logs_status', table_name='audit_logs')
    op.drop_index('idx_audit_logs_created_at', table_name='audit_logs')
    op.drop_index('idx_audit_logs_action', table_name='audit_logs')
    op.drop_index('idx_audit_logs_consumer_id', table_name='audit_logs')
    op.drop_table('audit_logs')

    op.drop_index('idx_system_configs_key', table_name='system_configs')
    op.drop_table('system_configs')

    op.drop_index('idx_messages_sent_at', table_name='messages')
    op.drop_index('idx_messages_created_at', table_name='messages')
    op.drop_index('idx_messages_status', table_name='messages')
    op.drop_index('idx_messages_bot_id', table_name='messages')
    op.drop_index('idx_messages_consumer_id', table_name='messages')
    op.drop_table('messages')

    op.drop_index('idx_consumers_created_at', table_name='consumers')
    op.drop_index('idx_consumers_type', table_name='consumers')
    op.drop_index('idx_consumers_status', table_name='consumers')
    op.drop_table('consumers')