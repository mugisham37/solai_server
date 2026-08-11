"""orders buyer_payload + restock/report tables

Revision ID: 0006_buyer
Revises: 0005_dashboard
Create Date: 2026-08-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006_buyer"
down_revision: str | None = "0005_dashboard"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "orders",
        sa.Column("buyer_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )

    op.create_table(
        "restock_notifies",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("shop_id", sa.String(64), nullable=False),
        sa.Column("product_id", sa.String(64), nullable=False),
        sa.Column("phone_digits", sa.String(32), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_restock_notifies_shop_id", "restock_notifies", ["shop_id"])
    op.create_index("ix_restock_notifies_product_id", "restock_notifies", ["product_id"])

    op.create_table(
        "listing_reports",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("shop_id", sa.String(64), nullable=False),
        sa.Column("product_id", sa.String(64), nullable=False),
        sa.Column("reason", sa.String(32), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_listing_reports_shop_id", "listing_reports", ["shop_id"])


def downgrade() -> None:
    op.drop_table("listing_reports")
    op.drop_table("restock_notifies")
    op.drop_column("orders", "buyer_payload")
