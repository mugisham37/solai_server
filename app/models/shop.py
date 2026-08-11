from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.draft import Base


class ShopRow(Base):
    __tablename__ = "shops"
    __table_args__ = (UniqueConstraint("phone_e164", name="uq_shops_phone_e164"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    phone_e164: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    slug: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    plan: Mapped[str] = mapped_column(String(16), nullable=False, default="free")
    consent_version: Mapped[str] = mapped_column(String(32), nullable=False)
    payout_destination: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    draft_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    city: Mapped[str] = mapped_column(String(64), nullable=False, default="Kigali")
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="RWF")
    lang: Mapped[str] = mapped_column(String(8), nullable=False, default="en")
    delivery_enabled: Mapped[bool] = mapped_column(Boolean(), default=True, nullable=False)
    pickup_enabled: Mapped[bool] = mapped_column(Boolean(), default=False, nullable=False)
    notify_sms: Mapped[bool] = mapped_column(Boolean(), default=True, nullable=False)
    notify_wa: Mapped[bool] = mapped_column(Boolean(), default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class ShopSessionRow(Base):
    __tablename__ = "shop_sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    shop_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class IdempotencyKeyRow(Base):
    __tablename__ = "idempotency_keys"
    __table_args__ = (
        UniqueConstraint("key", "endpoint", name="uq_idempotency_key_endpoint"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    key: Mapped[str] = mapped_column(String(128), nullable=False)
    endpoint: Mapped[str] = mapped_column(String(64), nullable=False)
    response_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class PhoneVerificationRow(Base):
    """Audit trail of successful OTP verifications (not the live OTP challenge)."""

    __tablename__ = "phone_verifications"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    phone_e164: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    channel: Mapped[str] = mapped_column(String(16), nullable=False)
    shop_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
