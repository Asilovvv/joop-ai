"""Message.media_ref: where a customer's photo, video, file or voice message lies in its channel (joop/web/media.py)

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
    if "media_ref" not in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("message")}:
        op.add_column("message", sa.Column("media_ref", sa.String(), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("message") as batch:
        batch.drop_column("media_ref")
