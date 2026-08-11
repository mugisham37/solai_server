"""product embeddings for price retrieval (pgvector Phase 1)

Revision ID: 0008_price_embeddings
Revises: 0007_rls
Create Date: 2026-08-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector

from alembic import op

revision: str = "0008_price_embeddings"
down_revision: str | None = "0007_rls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Gemini text-embedding-004 / gemini-embedding-001 default output size.
EMBEDDING_DIM = 768


def upgrade() -> None:
    op.add_column(
        "products",
        sa.Column("category", sa.String(64), nullable=False, server_default="General goods"),
    )
    op.add_column(
        "products",
        sa.Column("condition", sa.String(16), nullable=False, server_default="new"),
    )
    op.add_column(
        "products",
        sa.Column("embedding", Vector(EMBEDDING_DIM), nullable=True),
    )
    op.create_index("ix_products_category", "products", ["category"])
    op.create_index("ix_products_condition", "products", ["condition"])
    # HNSW + cosine distance — the standard pattern for this retrieval shape
    # (nearest-K comparables), doesn't need a separate vector database at
    # SolAI's scale per the build prompt's own guidance.
    op.execute(
        "CREATE INDEX ix_products_embedding_hnsw ON products "
        "USING hnsw (embedding vector_cosine_ops)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_products_embedding_hnsw")
    op.drop_index("ix_products_condition", table_name="products")
    op.drop_index("ix_products_category", table_name="products")
    op.drop_column("products", "embedding")
    op.drop_column("products", "condition")
    op.drop_column("products", "category")
