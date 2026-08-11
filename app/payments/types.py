"""Payment provider result types — amounts always amount_minor ints."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


CollectionStatus = Literal["pending", "succeeded", "failed", "cancelled"]
ProviderEventKind = Literal[
    "collection.succeeded",
    "collection.failed",
    "collection.cancelled",
    "disbursement.succeeded",
    "disbursement.failed",
]


class CollectionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    providerRef: str
    status: CollectionStatus = "pending"
    promptPhone: str


class CollectionStatusResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    providerRef: str
    status: CollectionStatus
    amountMinor: int | None = None
    currency: str | None = None


class DisbursementResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    providerRef: str
    status: Literal["pending", "succeeded", "failed"] = "pending"


class ProviderEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: ProviderEventKind
    providerRef: str
    amountMinor: int | None = None
    currency: str | None = None
    raw: dict = Field(default_factory=dict)
