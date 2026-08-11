"""products, publish jobs, slug history, share checklists

Revision ID: 0004_publish
Revises: 0003_shops
Create Date: 2026-08-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_publish"
down_revision: str | None = "0003_shops"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "products",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("shop_id", sa.String(64), nullable=False),
        sa.Column("draft_id", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("momo_enabled", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column(
            "buyer_protection_enabled", sa.Boolean(), nullable=False, server_default="true"
        ),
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
        sa.UniqueConstraint("draft_id", name="uq_products_draft_id"),
    )
    op.create_index("ix_products_shop_id", "products", ["shop_id"])
    op.create_index("ix_products_draft_id", "products", ["draft_id"])

    op.create_table(
        "publish_jobs",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("draft_id", sa.String(64), nullable=False),
        sa.Column("shop_id", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("stages", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("slug", sa.String(64), nullable=False),
        sa.Column("summary", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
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
        sa.UniqueConstraint("draft_id", name="uq_publish_jobs_draft_id"),
    )
    op.create_index("ix_publish_jobs_draft_id", "publish_jobs", ["draft_id"])
    op.create_index("ix_publish_jobs_shop_id", "publish_jobs", ["shop_id"])

    op.create_table(
        "slug_history",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("shop_id", sa.String(64), nullable=False),
        sa.Column("slug", sa.String(64), nullable=False),
        sa.Column("is_current", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint("slug", name="uq_slug_history_slug"),
    )
    op.create_index("ix_slug_history_shop_id", "slug_history", ["shop_id"])
    op.create_index("ix_slug_history_slug", "slug_history", ["slug"])

    op.create_table(
        "share_checklists",
        sa.Column("shop_id", sa.String(64), primary_key=True),
        sa.Column("family", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("customer", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("group", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("reposter", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("status", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_table("share_checklists")
    op.drop_table("slug_history")
    op.drop_table("publish_jobs")
    op.drop_table("products")
