"""Add capture task tracking table.

Revision ID: d7f2dda4800e
Revises: None
Create Date: 2026-04-27

The repository's older migration scripts live under
``database/migrations_legacy`` and are not part of the active Alembic graph.
This revision is therefore the active baseline for the restored database.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "d7f2dda4800e"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create the reply-capture task table and its query indexes."""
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


def downgrade() -> None:
    """Remove the reply-capture task table."""
    op.drop_index("idx_capture_task_created", table_name="capture_tasks")
    op.drop_index("idx_capture_task_message", table_name="capture_tasks")
    op.drop_index("idx_capture_task_status", table_name="capture_tasks")
    op.drop_table("capture_tasks")
