"""Business.holiday_hinted: the public holidays the morning digest already asked the owner to close (joop/holidays.py)

Revision ID: 0074
Revises: 0073
"""

from alembic import op
import sqlalchemy as sa


revision = "0074"
down_revision = "0073"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "holiday_hinted" not in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("business")}:
        op.add_column("business", sa.Column("holiday_hinted", sa.String(), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("business") as batch:
        batch.drop_column("holiday_hinted")
