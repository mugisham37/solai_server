"""generation jobs, allowance ledger, price baselines

Revision ID: 0002_generation
Revises: 0001_drafts
Create Date: 2026-08-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_generation"
down_revision: str | None = "0001_drafts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BASELINES = [
    ("Jewellery · handmade", "new", "RWF", 8500, 4000, 14000),
    ("Clothing · resale", "new", "RWF", 12000, 5000, 35000),
    ("Clothing · resale", "used-good", "RWF", 7000, 2000, 20000),
    ("Food · made to order", "new", "RWF", 5000, 1500, 15000),
    ("Beauty · service", "new", "RWF", 10000, 3000, 40000),
    ("Repairs · service", "new", "RWF", 8000, 2000, 30000),
    ("Creative · service", "new", "RWF", 15000, 5000, 80000),
    ("Classes · booking", "new", "RWF", 20000, 5000, 100000),
    ("General goods", "new", "RWF", 8000, 2000, 25000),
    ("General goods", "used-good", "RWF", 5000, 1000, 15000),
]


def upgrade() -> None:
    op.create_table(
        "generation_jobs",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("draft_id", sa.String(64), nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("charged_allowance", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("input_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("result_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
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
    )
    op.create_index("ix_generation_jobs_draft_id", "generation_jobs", ["draft_id"])
    op.create_index("ix_generation_jobs_idempotency_key", "generation_jobs", ["idempotency_key"])

    op.create_table(
        "generation_allowance_events",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("subject_key", sa.String(128), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("delta", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(64), nullable=False),
        sa.Column("job_id", sa.String(64), nullable=True),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.UniqueConstraint("idempotency_key", name="uq_generation_allowance_idempotency"),
    )
    op.create_index(
        "ix_generation_allowance_events_subject_key",
        "generation_allowance_events",
        ["subject_key"],
    )
    op.create_index("ix_generation_allowance_events_day", "generation_allowance_events", ["day"])
    op.create_index("ix_generation_allowance_events_job_id", "generation_allowance_events", ["job_id"])

    op.create_table(
        "category_price_baselines",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("category", sa.String(128), nullable=False),
        sa.Column("condition", sa.String(32), nullable=False),
        sa.Column("currency", sa.String(8), nullable=False),
        sa.Column("median_minor", sa.Integer(), nullable=False),
        sa.Column("range_low_minor", sa.Integer(), nullable=False),
        sa.Column("range_high_minor", sa.Integer(), nullable=False),
        sa.Column("explanation_template", sa.Text(), nullable=False),
        sa.UniqueConstraint(
            "category", "condition", "currency", name="uq_category_price_baseline"
        ),
    )

    baselines = sa.table(
        "category_price_baselines",
        sa.column("id", sa.String),
        sa.column("category", sa.String),
        sa.column("condition", sa.String),
        sa.column("currency", sa.String),
        sa.column("median_minor", sa.Integer),
        sa.column("range_low_minor", sa.Integer),
        sa.column("range_high_minor", sa.Integer),
        sa.column("explanation_template", sa.Text),
    )
    rows = []
    for i, (cat, cond, cur, med, low, high) in enumerate(BASELINES):
        rows.append(
            {
                "id": f"baseline-{i:02d}",
                "category": cat,
                "condition": cond,
                "currency": cur,
                "median_minor": med,
                "range_low_minor": low,
                "range_high_minor": high,
                "explanation_template": (
                    "Early Kigali baseline for this category. "
                    "comparisonCount is 0 until real marketplace comps accumulate."
                ),
            }
        )
    op.bulk_insert(baselines, rows)


def downgrade() -> None:
    op.drop_table("category_price_baselines")
    op.drop_index("ix_generation_allowance_events_job_id", table_name="generation_allowance_events")
    op.drop_index("ix_generation_allowance_events_day", table_name="generation_allowance_events")
    op.drop_index(
        "ix_generation_allowance_events_subject_key", table_name="generation_allowance_events"
    )
    op.drop_table("generation_allowance_events")
    op.drop_index("ix_generation_jobs_idempotency_key", table_name="generation_jobs")
    op.drop_index("ix_generation_jobs_draft_id", table_name="generation_jobs")
    op.drop_table("generation_jobs")
