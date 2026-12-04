"""Business.closed_dates: whole days a business is closed besides its weekly days off (New Year, a holiday, a vacation)

No times are offered on them, the AI knows it is not a working day, and the panel says which bookings already fall
on them.

Revision ID: 0072
Revises: 0071
"""

from alembic import op
import sqlalchemy as sa


revision = "0072"
down_revision = "0071"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "closed_dates" not in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("business")}:
        op.add_column("business", sa.Column("closed_dates", sa.String(), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("business") as batch:
        batch.drop_column("closed_dates")
