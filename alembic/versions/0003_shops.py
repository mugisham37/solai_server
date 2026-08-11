"""shops, sessions, idempotency, phone verifications

Revision ID: 0003_shops
Revises: 0002_generation
Create Date: 2026-08-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_shops"
down_revision: str | None = "0002_generation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # drafts.shop_id was originally UUID; shops use opaque string ids.
    op.execute("ALTER TABLE drafts ALTER COLUMN shop_id TYPE VARCHAR(64) USING shop_id::text")

    op.create_table(
        "shops",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("phone_e164", sa.String(32), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("slug", sa.String(64), nullable=False),
        sa.Column("plan", sa.String(16), nullable=False, server_default="free"),
        sa.Column("consent_version", sa.String(32), nullable=False),
        sa.Column("payout_destination", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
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
        sa.UniqueConstraint("phone_e164", name="uq_shops_phone_e164"),
        sa.UniqueConstraint("slug", name="uq_shops_slug"),
    )
    op.create_index("ix_shops_phone_e164", "shops", ["phone_e164"])
    op.create_index("ix_shops_slug", "shops", ["slug"])

    op.create_table(
        "shop_sessions",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("shop_id", sa.String(64), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint("token_hash", name="uq_shop_sessions_token_hash"),
    )
    op.create_index("ix_shop_sessions_shop_id", "shop_sessions", ["shop_id"])
    op.create_index("ix_shop_sessions_token_hash", "shop_sessions", ["token_hash"])

    op.create_table(
        "idempotency_keys",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("key", sa.String(128), nullable=False),
        sa.Column("endpoint", sa.String(64), nullable=False),
        sa.Column("response_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint("key", "endpoint", name="uq_idempotency_key_endpoint"),
    )

    op.create_table(
        "phone_verifications",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("phone_e164", sa.String(32), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("channel", sa.String(16), nullable=False),
        sa.Column("shop_id", sa.String(64), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
    )
    op.create_index("ix_phone_verifications_phone_e164", "phone_verifications", ["phone_e164"])
    op.create_index("ix_phone_verifications_shop_id", "phone_verifications", ["shop_id"])


def downgrade() -> None:
    op.drop_table("phone_verifications")
    op.drop_table("idempotency_keys")
    op.drop_table("shop_sessions")
    op.drop_table("shops")
