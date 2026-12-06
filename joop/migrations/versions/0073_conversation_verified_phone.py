"""Conversation.verified_phone: the chat's own number, vouched for by the channel

Telegram's «share my contact» sends the number of the account that taps it. With it the AI may recognise a returning
customer in a new chat; a number typed into the chat can be anybody's and opens nothing (joop/memberships.py).

Revision ID: 0073
Revises: 0072
"""

from alembic import op
import sqlalchemy as sa


revision = "0073"
down_revision = "0072"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "verified_phone" not in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("conversation")}:
        op.add_column("conversation", sa.Column("verified_phone", sa.String(), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("conversation") as batch:
        batch.drop_column("verified_phone")
