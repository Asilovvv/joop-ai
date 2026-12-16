"""Deals: a board of stages for long sales (joop/deals.py)

DealPipeline (one board a business for now), DealStage (its columns: open, won, lost), Deal (a sale staff move by
hand; the sums are counted by code) and DealEvent (the deal's history, with stage names copied in).

Revision ID: 0077
Revises: 0076
"""

from alembic import op
import sqlalchemy as sa
import sqlmodel


revision = "0077"
down_revision = "0076"
branch_labels = None
depends_on = None

TEXT = sqlmodel.sql.sqltypes.AutoString


def upgrade() -> None:
    if "deal" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "dealpipeline",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("business_id", sa.Integer(), nullable=False),
        sa.Column("name", TEXT(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["business_id"], ["business.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_dealpipeline_business_id", "dealpipeline", ["business_id"])
    op.create_table(
        "dealstage",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("business_id", sa.Integer(), nullable=False),
        sa.Column("pipeline_id", sa.Integer(), nullable=False),
        sa.Column("name", TEXT(), nullable=False),
        sa.Column("kind", TEXT(), nullable=False),
        sa.Column("sort", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["business_id"], ["business.id"]),
        sa.ForeignKeyConstraint(["pipeline_id"], ["dealpipeline.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_dealstage_business_id", "dealstage", ["business_id"])
    op.create_index("ix_dealstage_pipeline_id", "dealstage", ["pipeline_id"])
    op.create_table(
        "deal",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("business_id", sa.Integer(), nullable=False),
        sa.Column("stage_id", sa.Integer(), nullable=False),
        sa.Column("title", TEXT(), nullable=False),
        sa.Column("amount", sa.Integer(), nullable=True),
        sa.Column("currency", TEXT(), nullable=False),
        sa.Column("customer_name", TEXT(), nullable=False),
        sa.Column("customer_phone", TEXT(), nullable=False),
        sa.Column("description", TEXT(), nullable=False),
        sa.Column("lead_id", sa.Integer(), nullable=True),
        sa.Column("conversation_id", sa.Integer(), nullable=True),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("lost_reason", TEXT(), nullable=False),
        sa.Column("sort", sa.Integer(), nullable=False),
        sa.Column("created_by", TEXT(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("closed_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["business_id"], ["business.id"]),
        sa.ForeignKeyConstraint(["stage_id"], ["dealstage.id"]),
        sa.ForeignKeyConstraint(["lead_id"], ["lead.id"]),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversation.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["paneluser.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_deal_business_id", "deal", ["business_id"])
    op.create_index("ix_deal_stage_id", "deal", ["stage_id"])
    op.create_index("ix_deal_lead_id", "deal", ["lead_id"])
    op.create_table(
        "dealevent",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("business_id", sa.Integer(), nullable=False),
        sa.Column("deal_id", sa.Integer(), nullable=False),
        sa.Column("kind", TEXT(), nullable=False),
        sa.Column("text", TEXT(), nullable=False),
        sa.Column("who", TEXT(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["business_id"], ["business.id"]),
        sa.ForeignKeyConstraint(["deal_id"], ["deal.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_dealevent_business_id", "dealevent", ["business_id"])
    op.create_index("ix_dealevent_deal_id", "dealevent", ["deal_id"])


def downgrade() -> None:
    for table in ("dealevent", "deal", "dealstage", "dealpipeline"):
        op.drop_table(table)
