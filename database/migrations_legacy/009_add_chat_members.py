"""
Add chat_members table.
Revision ID: 009
Revises: 008
Create Date: 2026-03-24

此迁移包含：
1. 创建 chat_members 表 (Task 4B)
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '009'
down_revision = '008'
branch_labels = None
depends_on = '008'

def upgrade():
    # 1. 创建 chat_members 表
    op.create_table('chat_members',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('chat_id', sa.String(length=128), nullable=False),
        sa.Column('bot_id', sa.String(length=128), nullable=False),
        sa.Column('user_id', sa.String(length=128), nullable=False),
        sa.Column('name', sa.String(length=128), nullable=False),
        sa.Column('tenant_key', sa.String(length=128), nullable=True),
        sa.Column('role', sa.String(length=32), server_default='member', nullable=False),
        sa.Column('joined_at', sa.DateTime(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.Column('status', sa.String(length=32), server_default='active', nullable=False),
        sa.Column('updated_at', sa.DateTime(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),

        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('chat_id', 'user_id', name='uix_chat_member_chat_user'),
    )
    
    op.create_index('ix_chat_members_id', 'chat_members', ['id'])
    op.create_index('ix_chat_members_chat_id', 'chat_members', ['chat_id'])
    op.create_index('ix_chat_members_bot_id', 'chat_members', ['bot_id'])
    op.create_index('ix_chat_members_user_id', 'chat_members', ['user_id'])
    op.create_index('idx_chat_members_chat_role', 'chat_members', ['chat_id', 'role'])


def downgrade():
    op.drop_index('idx_chat_members_chat_role', table_name='chat_members')
    op.drop_index('ix_chat_members_user_id', table_name='chat_members')
    op.drop_index('ix_chat_members_bot_id', table_name='chat_members')
    op.drop_index('ix_chat_members_chat_id', table_name='chat_members')
    op.drop_index('ix_chat_members_id', table_name='chat_members')
    
    op.drop_table('chat_members')
