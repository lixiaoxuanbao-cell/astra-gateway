"""
Align Bot ORM with actual DB schema - add last_used_at column
Revision ID: 007
Revises: 006
Create Date: 2026-03-22

此迁移添加：
1. last_used_at 字段 - Bot 最后使用时间（可空）
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

# revision identifiers, used by Alembic.
revision = '007'
down_revision = '006'
branch_labels = None
depends_on = '006'


def _column_exists(table_name: str, column_name: str) -> bool:
    """检查列是否已存在（幂等性保护）"""
    bind = op.get_bind()
    inspector = inspect(bind)
    columns = [col['name'] for col in inspector.get_columns(table_name)]
    return column_name in columns


def upgrade():
    # 添加 last_used_at 字段 — Bot 最后使用时间
    if not _column_exists('bots', 'last_used_at'):
        op.add_column('bots',
            sa.Column('last_used_at', sa.DateTime(), nullable=True)
        )


def downgrade():
    # 删除 last_used_at 字段
    if _column_exists('bots', 'last_used_at'):
        op.drop_column('bots', 'last_used_at')
