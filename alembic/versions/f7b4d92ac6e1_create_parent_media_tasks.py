"""Create parent_media_tasks for the async media adapter contract.

Revision ID: f7b4d92ac6e1
Revises: e01dd23d5107
Create Date: 2026-10-07

测试渲染管线 v4 第一步：AIService 异步媒体渲染适配器的任务表。
契约真源见 AIService 仓库 docs/parent-media-async-adapter-contract.md：
(principal, idempotency_key) 唯一绑定 + 状态机 CHECK + 终态字段。
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


# revision identifiers, used by Alembic.
revision: str = "f7b4d92ac6e1"
down_revision: Union[str, None] = "e01dd23d5107"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create the parent_media_tasks table."""
    op.create_table(
        "parent_media_tasks",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("task_id", sa.String(length=160), nullable=False),
        sa.Column("principal", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("request_digest", sa.String(length=71), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("capability", sa.String(length=32), nullable=False),
        sa.Column("request_payload", JSONB(), nullable=False),
        sa.Column("result_payload", JSONB(), nullable=True),
        sa.Column("receipt_payload", JSONB(), nullable=True),
        sa.Column("error_code", sa.String(length=80), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("ticket_message_id", sa.String(length=128), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("terminal_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("task_id"),
        sa.UniqueConstraint("principal", "idempotency_key", name="uq_parent_media_task_key"),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')",
            name="ck_parent_media_task_status",
        ),
    )
    op.create_index(
        "ix_parent_media_tasks_task_id", "parent_media_tasks", ["task_id"], unique=True
    )
    op.create_index(
        "ix_parent_media_tasks_status", "parent_media_tasks", ["status"]
    )


def downgrade() -> None:
    """Drop the parent_media_tasks table."""
    op.drop_index("ix_parent_media_tasks_status", table_name="parent_media_tasks")
    op.drop_index("ix_parent_media_tasks_task_id", table_name="parent_media_tasks")
    op.drop_table("parent_media_tasks")
