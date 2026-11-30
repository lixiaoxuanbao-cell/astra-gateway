"""
Migrate bot bindings data from legacy tables
Revision ID: 006
Revises: 005
Create Date: 2026-03-21

此迁移将旧数据合并迁移到 consumer_bot_bindings 新表：
1. consumer_bot_mappings 表（consumer_name + bot_id）
2. consumers.allowed_bots JSON 字段（bot_id 数组）

迁移策略：
- consumer_bot_mappings 通过 consumer_name 关联 consumers.name 获取 consumer_id
- allowed_bots 通过 jsonb_array_elements_text 展开 JSON 数组
- ON CONFLICT DO NOTHING 避免重复插入
- 迁移数据使用 chat_id='default' 作为占位标记，便于 downgrade 回滚
"""
from alembic import op


# revision identifiers, used by Alembic.
revision = '006'
down_revision = '005'
branch_labels = None
depends_on = '005'


def upgrade():
    # 步骤1：从 consumer_bot_mappings 迁移
    # consumer_bot_mappings.consumer_name 对应 consumers.name
    # 插入时 chat_id 使用 'default' 占位，chat_type 为 'p2p'，标记为默认会话
    op.execute("""
        INSERT INTO consumer_bot_bindings
            (consumer_id, bot_id, chat_id, chat_type, is_default, status)
        SELECT
            c.consumer_id,
            m.bot_id,
            'default',
            'p2p',
            TRUE,
            'active'
        FROM consumer_bot_mappings m
        JOIN consumers c ON c.name = m.consumer_name
        ON CONFLICT (consumer_id, bot_id, chat_id) DO NOTHING
    """)

    # 步骤2：从 consumers.allowed_bots JSON 字段补充迁移
    # 使用 jsonb_array_elements_text 展开 JSON 数组
    # 仅处理 allowed_bots 非 NULL 且非空数组的记录
    # is_default 设为 FALSE，避免覆盖步骤1中已标记的默认会话
    op.execute("""
        INSERT INTO consumer_bot_bindings
            (consumer_id, bot_id, chat_id, chat_type, is_default, status)
        SELECT
            c.consumer_id,
            bot_id_value,
            'default',
            'p2p',
            FALSE,
            'active'
        FROM consumers c,
            jsonb_array_elements_text(c.allowed_bots::jsonb) AS bot_id_value
        WHERE c.allowed_bots IS NOT NULL
          AND c.allowed_bots::text != '[]'
          AND c.allowed_bots::text != 'null'
        ON CONFLICT (consumer_id, bot_id, chat_id) DO NOTHING
    """)


def downgrade():
    # 回滚：删除由本次迁移插入的数据（chat_id='default' 为迁移标记）
    op.execute("""
        DELETE FROM consumer_bot_bindings
        WHERE chat_id = 'default'
    """)
