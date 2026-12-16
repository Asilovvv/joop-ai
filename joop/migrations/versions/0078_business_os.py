"""Business OS: the company's API key, and the deal id of each booking, request and order sent there

Revision ID: 0078
Revises: 0077
"""

from alembic import op
import sqlalchemy as sa
import sqlmodel


revision = "0078"
down_revision = "0077"
branch_labels = None
depends_on = None

S = sqlmodel.sql.sqltypes.AutoString

COLUMNS = {
    "business": [
        sa.Column("bos_key", S(), nullable=False, server_default=""),
        sa.Column("bos_company", S(), nullable=False, server_default=""),
        sa.Column("bos_synced_at", sa.DateTime(), nullable=True),
        sa.Column("bos_error", S(), nullable=False, server_default=""),
    ],
    "booking": [sa.Column("bos_id", S(), nullable=False, server_default="")],
    "lead": [sa.Column("bos_id", S(), nullable=False, server_default="")],
    "order": [sa.Column("bos_id", S(), nullable=False, server_default="")],
}


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    for table, columns in COLUMNS.items():
        existing = {c["name"] for c in inspector.get_columns(table)}
        for column in columns:
            if column.name not in existing:
                op.add_column(table, column)


def downgrade() -> None:
    for table, columns in COLUMNS.items():
        with op.batch_alter_table(table) as batch:
            for column in columns:
                batch.drop_column(column.name)
