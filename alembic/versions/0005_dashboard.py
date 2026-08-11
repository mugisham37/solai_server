"""orders, ledger, payouts, notifications, boost, product views + shop settings

Revision ID: 0005_dashboard
Revises: 0004_publish
Create Date: 2026-08-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_dashboard"
down_revision: str | None = "0004_publish"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("shops", sa.Column("draft_id", sa.String(64), nullable=True))
    op.add_column(
        "shops", sa.Column("city", sa.String(64), nullable=False, server_default="Kigali")
    )
    op.add_column(
        "shops", sa.Column("currency", sa.String(8), nullable=False, server_default="RWF")
    )
    op.add_column(
        "shops", sa.Column("lang", sa.String(8), nullable=False, server_default="en")
    )
    op.add_column(
        "shops",
        sa.Column("delivery_enabled", sa.Boolean(), nullable=False, server_default="true"),
    )
    op.add_column(
        "shops",
        sa.Column("pickup_enabled", sa.Boolean(), nullable=False, server_default="false"),
    )
    op.add_column(
        "shops", sa.Column("notify_sms", sa.Boolean(), nullable=False, server_default="true")
    )
    op.add_column(
        "shops", sa.Column("notify_wa", sa.Boolean(), nullable=False, server_default="true")
    )
    op.create_index("ix_shops_draft_id", "shops", ["draft_id"])

    op.create_table(
        "orders",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("shop_id", sa.String(64), nullable=False),
        sa.Column("product_id", sa.String(64), nullable=False),
        sa.Column("internal_status", sa.String(32), nullable=False),
        sa.Column("seller_status", sa.String(16), nullable=False),
        sa.Column("buyer_name", sa.String(120), nullable=False),
        sa.Column("buyer_area", sa.String(120), nullable=False),
        sa.Column("buyer_phone_e164", sa.String(32), nullable=True),
        sa.Column("qty", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(8), nullable=False),
        sa.Column("item_minor", sa.Integer(), nullable=False),
        sa.Column("delivery_minor", sa.Integer(), nullable=False),
        sa.Column("fee_minor", sa.Integer(), nullable=False),
        sa.Column("disbursement_minor", sa.Integer(), nullable=False),
        sa.Column("delivery_code", sa.String(8), nullable=False),
        sa.Column("courier_label", sa.String(120), nullable=False),
        sa.Column("problem_reason", sa.Text(), nullable=True),
        sa.Column("settled_seconds", sa.Integer(), nullable=True),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_orders_shop_id", "orders", ["shop_id"])
    op.create_index("ix_orders_product_id", "orders", ["product_id"])

    op.create_table(
        "order_events",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("order_id", sa.String(64), nullable=False),
        sa.Column("shop_id", sa.String(64), nullable=False),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("actor", sa.String(32), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_order_events_order_id", "order_events", ["order_id"])
    op.create_index("ix_order_events_shop_id", "order_events", ["shop_id"])

    op.create_table(
        "ledger_entries",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("shop_id", sa.String(64), nullable=False),
        sa.Column("order_id", sa.String(64), nullable=True),
        sa.Column("entry_type", sa.String(32), nullable=False),
        sa.Column("amount_minor", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(8), nullable=False),
        sa.Column("reference", sa.String(128), nullable=True),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint("idempotency_key", name="uq_ledger_idempotency"),
    )
    op.create_index("ix_ledger_entries_shop_id", "ledger_entries", ["shop_id"])
    op.create_index("ix_ledger_entries_order_id", "ledger_entries", ["order_id"])

    op.create_table(
        "payouts",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("shop_id", sa.String(64), nullable=False),
        sa.Column("order_id", sa.String(64), nullable=False),
        sa.Column("amount_minor", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(8), nullable=False),
        sa.Column("settled_seconds", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_payouts_shop_id", "payouts", ["shop_id"])
    op.create_index("ix_payouts_order_id", "payouts", ["order_id"])

    op.create_table(
        "notifications",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("shop_id", sa.String(64), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("subtitle", sa.String(300), nullable=False),
        sa.Column("subject", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("read", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_notifications_shop_id", "notifications", ["shop_id"])

    op.create_table(
        "boost_campaigns",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("shop_id", sa.String(64), nullable=False),
        sa.Column("product_id", sa.String(64), nullable=False),
        sa.Column("budget_minor", sa.Integer(), nullable=False),
        sa.Column("estimated_reach", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_boost_campaigns_shop_id", "boost_campaigns", ["shop_id"])
    op.create_index("ix_boost_campaigns_product_id", "boost_campaigns", ["product_id"])

    op.create_table(
        "product_views",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("shop_id", sa.String(64), nullable=False),
        sa.Column("product_id", sa.String(64), nullable=False),
        sa.Column(
            "viewed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_product_views_shop_id", "product_views", ["shop_id"])
    op.create_index("ix_product_views_product_id", "product_views", ["product_id"])
    op.create_index("ix_product_views_viewed_at", "product_views", ["viewed_at"])


def downgrade() -> None:
    op.drop_table("product_views")
    op.drop_table("boost_campaigns")
    op.drop_table("notifications")
    op.drop_table("payouts")
    op.drop_table("ledger_entries")
    op.drop_table("order_events")
    op.drop_table("orders")
    op.drop_index("ix_shops_draft_id", table_name="shops")
    op.drop_column("shops", "notify_wa")
    op.drop_column("shops", "notify_sms")
    op.drop_column("shops", "pickup_enabled")
    op.drop_column("shops", "delivery_enabled")
    op.drop_column("shops", "lang")
    op.drop_column("shops", "currency")
    op.drop_column("shops", "city")
    op.drop_column("shops", "draft_id")
