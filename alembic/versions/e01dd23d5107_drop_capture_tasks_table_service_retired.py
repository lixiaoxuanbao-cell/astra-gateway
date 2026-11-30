"""Drop the retired capture_tasks table.

Revision ID: e01dd23d5107
Revises: d7f2dda4800e
Create Date: 2026-08-23

ReplyCaptureService 及整条 capture_task 链路已于 2026-08 退役删除
（回复推送改由 ~/.claude/hooks/transcript_watcher.py 完成），
表内仅剩无人消费的历史任务记录，随本迁移一并清除。
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "e01dd23d5107"
down_revision: Union[str, None] = "d7f2dda4800e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Drop the retired reply-capture task table (indexes go with it)."""
    op.drop_table("capture_tasks")


def downgrade() -> None:
    """Restore the capture_tasks table exactly as d7f2dda4800e created it."""
    op.create_table(
        "capture_tasks",
        sa.Column("task_id", sa.String(length=64), nullable=False),
        sa.Column("message_id", sa.String(length=64), nullable=False),
        sa.Column("bot_id", sa.String(length=64), nullable=False),
        sa.Column("chat_id", sa.String(length=64), nullable=False),
        sa.Column("session_id", sa.String(length=64), nullable=True),
        sa.Column("jsonl_path", sa.String(length=512), nullable=True),
        sa.Column("captured_content", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'pending_capture'"),
        ),
        sa.Column("error_category", sa.String(length=32), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("task_type", sa.String(length=32), nullable=True),
        sa.Column(
            "baseline_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "timeout_seconds",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("-1"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("last_heartbeat_at", sa.DateTime(), nullable=True),
        sa.Column(
            "heartbeat_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.PrimaryKeyConstraint("task_id"),
    )
    op.create_index("idx_capture_task_status", "capture_tasks", ["status"])
    op.create_index("idx_capture_task_message", "capture_tasks", ["message_id"])
    op.create_index("idx_capture_task_created", "capture_tasks", ["created_at"])
