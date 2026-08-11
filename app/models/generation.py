from datetime import date, datetime
from typing import Any

from sqlalchemy import Boolean, Date, DateTime, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.draft import Base


class GenerationJobRow(Base):
    __tablename__ = "generation_jobs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    draft_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False, default="analyse")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    charged_allowance: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=False)
    input_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    result_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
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


class GenerationAllowanceEventRow(Base):
    __tablename__ = "generation_allowance_events"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_generation_allowance_idempotency"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    subject_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    # subject_key = draft session hash or shop_id once migrated
    day: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    delta: Mapped[int] = mapped_column(Integer, nullable=False)
    # negative = charge, positive = credit/refund
    reason: Mapped[str] = mapped_column(String(64), nullable=False)
    job_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class CategoryPriceBaselineRow(Base):
    __tablename__ = "category_price_baselines"
    __table_args__ = (
        UniqueConstraint("category", "condition", "currency", name="uq_category_price_baseline"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    category: Mapped[str] = mapped_column(String(128), nullable=False)
    condition: Mapped[str] = mapped_column(String(32), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="RWF")
    median_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    range_low_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    range_high_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    explanation_template: Mapped[str] = mapped_column(Text, nullable=False)
