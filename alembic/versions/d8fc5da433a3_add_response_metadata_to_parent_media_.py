"""add response_metadata to parent_media_tasks

Revision ID: d8fc5da433a3
Revises: f7b4d92ac6e1
Create Date: 2026-10-09 00:07:45.973982
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = 'd8fc5da433a3'
down_revision = 'f7b4d92ac6e1'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "parent_media_tasks",
        sa.Column("response_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade():
    op.drop_column("parent_media_tasks", "response_metadata")
