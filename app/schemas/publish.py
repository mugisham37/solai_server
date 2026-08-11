"""Publish wire schemas — mirror solai_web/src/types/live.ts."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

SHOP_HOST = "https://solai.shop"
PUBLISH_POLL_MS = 400
SLUG_MIN_LENGTH = 3
SLUG_MAX_LENGTH = 30
SLUG_FREE_CHANGES = 1

PublishStageStatus = Literal["pending", "active", "done"]


class PublishStage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    label: str
    status: PublishStageStatus


class LiveProductSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    priceMinor: int
    currency: Literal["RWF", "UGX", "KES", "TZS"]
    stock: int
    imageCount: int
    madeToOrder: bool


class LivePayoutSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    railLabel: str
    maskedIdentifier: str
    holderName: str


class LiveSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shopName: str
    shopSlug: str
    shopUrl: str
    product: LiveProductSummary
    payout: LivePayoutSummary
    slugChangesRemaining: int


class PublishRunning(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phase: Literal["running"] = "running"
    stages: list[PublishStage]
    progress: int


class PublishDone(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phase: Literal["done"] = "done"
    summary: LiveSummary


class PublishFailed(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phase: Literal["failed"] = "failed"
    message: str


PublishStatus = Annotated[
    PublishRunning | PublishDone | PublishFailed,
    Field(discriminator="phase"),
]


class SlugAvailable(BaseModel):
    available: Literal[True] = True


class SlugUnavailable(BaseModel):
    available: Literal[False] = False
    reason: Literal["taken", "reserved", "invalid"]
    suggestions: list[str] = Field(default_factory=list)


SlugCheckResult = Annotated[SlugAvailable | SlugUnavailable, Field(discriminator="available")]


class SlugChangeOk(BaseModel):
    ok: Literal[True] = True
    slug: str
    shopUrl: str


class SlugChangeFail(BaseModel):
    ok: Literal[False] = False
    reason: Literal["taken", "reserved", "invalid", "no-changes-left"]
    message: str


SlugChangeResult = Annotated[SlugChangeOk | SlugChangeFail, Field(discriminator="ok")]

PUBLISH_STAGES = (
    {"id": "reserve", "label": "Reserving your link", "ms": 400},
    {"id": "listing", "label": "Publishing your listing", "ms": 400},
    {"id": "payments", "label": "Turning on mobile money payments", "ms": 350},
    {"id": "protection", "label": "Switching on buyer protection", "ms": 350},
    {"id": "qr", "label": "Printing your QR code", "ms": 300},
)


def shop_url_for_slug(slug: str) -> str:
    return f"{SHOP_HOST}/{slug}"
