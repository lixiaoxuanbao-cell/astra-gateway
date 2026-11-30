"""
Refactor Bot capability to direction and extend GatewaySession.
Revision ID: 011
Revises: 009
Create Date: 2026-03-26

此迁移包含：
1. 重命名 bots.capability → direction
2. 更新 direction 默认值为 'receive'
3. 配置各 bot 的 direction 值
4. 设置 bot_extra.owner_consumer_id
5. 扩展 gateway_sessions 表：添加 pid, process_name, last_heartbeat
6. 标记 consumer_bot_bindings 为 deprecated
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = '011'
down_revision = '010'
branch_labels = None
depends_on = '010'


def upgrade():
    # -------------------------------------------------------------
    # 1. 重命名 capability → direction
    # -------------------------------------------------------------
    op.execute("ALTER TABLE bots RENAME COLUMN capability TO direction")

    # -------------------------------------------------------------
    # 2. 更新 direction 默认值为 'receive'
    # -------------------------------------------------------------
    op.execute("ALTER TABLE bots ALTER COLUMN direction SET DEFAULT 'receive'")

    # -------------------------------------------------------------
    # 3. 更新 direction 值：双向通讯 bots 设为 'both'
    # -------------------------------------------------------------
    op.execute("""
        UPDATE bots
        SET direction = 'both'
        WHERE bot_id IN ('astra', 'bot_extra', 'ops')
    """)

    # -------------------------------------------------------------
    # 4. 确保单向接收 bots 设为 'receive'
    # -------------------------------------------------------------
    op.execute("""
        UPDATE bots
        SET direction = 'receive'
        WHERE bot_id IN ('bot_feed_a', 'bot_feed_b', 'invest')
    """)

    # -------------------------------------------------------------
    # 5. 设置 bot_extra.owner_consumer_id
    # -------------------------------------------------------------
    op.execute("""
        UPDATE bots
        SET owner_consumer_id = 'claude_default'
        WHERE bot_id = 'bot_extra'
    """)

    # -------------------------------------------------------------
    # 6. 扩展 gateway_sessions 表：添加进程相关字段
    # -------------------------------------------------------------
    op.add_column('gateway_sessions',
        sa.Column('pid', sa.Integer(), nullable=True)
    )
    op.add_column('gateway_sessions',
        sa.Column('process_name', sa.String(length=64), nullable=True)
    )
    op.add_column('gateway_sessions',
        sa.Column('last_heartbeat', sa.TIMESTAMP(), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=True)
    )

    # 添加索引
    op.create_index('idx_gw_sessions_pid', 'gateway_sessions', ['pid'])

    # -------------------------------------------------------------
    # 7. 标记 consumer_bot_bindings 为 deprecated
    # -------------------------------------------------------------
    op.execute("""
        COMMENT ON TABLE consumer_bot_bindings IS
        'DEPRECATED: Functionality merged into GatewaySession. Use Bot.owner_consumer_id for consumer routing.'
    """)


def downgrade():
    # 回滚：移除 GatewaySession 新增字段
    op.drop_index('idx_gw_sessions_pid', table_name='gateway_sessions')
    op.drop_column('gateway_sessions', 'last_heartbeat')
    op.drop_column('gateway_sessions', 'process_name')
    op.drop_column('gateway_sessions', 'pid')

    # 回滚：移除 bot_extra.owner_consumer_id
    op.execute("""
        UPDATE bots
        SET owner_consumer_id = NULL
        WHERE bot_id = 'bot_extra'
    """)

    # 回滚：恢复 capability 列名和默认值
    op.execute("ALTER TABLE bots RENAME COLUMN direction TO capability")
    op.execute("ALTER TABLE bots ALTER COLUMN capability SET DEFAULT 'both'")

    # 回滚：移除 deprecated 注释
    op.execute("COMMENT ON TABLE consumer_bot_bindings IS NULL")
