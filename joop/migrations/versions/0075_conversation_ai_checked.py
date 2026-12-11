"""Conversation.ai_checked_at: the owner read this dialogue in «Разбор недели» (joop/weekly_review.py)

Revision ID: 0075
Revises: 0074
"""

from alembic import op
import sqlalchemy as sa


revision = "0075"
down_revision = "0074"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "ai_checked_at" not in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("conversation")}:
        op.add_column("conversation", sa.Column("ai_checked_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("conversation") as batch:
        batch.drop_column("ai_checked_at")
