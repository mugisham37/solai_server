from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import Boolean, DateTime, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.draft import Base

# Gemini text-embedding-004 / gemini-embedding-001 default output size.
EMBEDDING_DIM = 768


class ProductRow(Base):
    __tablename__ = "products"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    shop_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    draft_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="live")
    # live | oos | draft
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="General goods")
    condition: Mapped[str] = mapped_column(String(16), nullable=False, default="new")
    # Nearest-K price-comparable retrieval (pgvector). Nullable: populated
    # best-effort at publish time — a missing embedding just means this
    # product doesn't contribute to future price suggestions, never a
    # blocker to publishing.
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM), nullable=True)
    momo_enabled: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=True)
    buyer_protection_enabled: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class PublishJobRow(Base):
    __tablename__ = "publish_jobs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    draft_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    shop_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    # queued | running | done | failed
    progress: Mapped[int] = mapped_column(Integer(), nullable=False, default=0)
    stages: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    slug: Mapped[str] = mapped_column(String(64), nullable=False)
    summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class SlugHistoryRow(Base):
    __tablename__ = "slug_history"
    __table_args__ = (UniqueConstraint("slug", name="uq_slug_history_slug"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    shop_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    slug: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    is_current: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ShareChecklistRow(Base):
    __tablename__ = "share_checklists"

    shop_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    family: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=False)
    customer: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=False)
    group: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=False)
    reposter: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=False)
    status: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
