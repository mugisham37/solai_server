from datetime import datetime
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field


class VisionExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item: str
    material: str
    color: str
    category: str
    condition_guess: str = "new"
    confidence: float = Field(ge=0, le=1)
    unclear: bool = False
    issues: list[str] = Field(default_factory=list)
    policy_blocked: bool = False
    policy_reason: str | None = None
    policy_rule: str | None = None


class ListingCopy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title_en: str
    description_en: str
    title_rw: str
    description_rw: str
    variants: list[str] = Field(default_factory=list)
    tone_variants_en: dict[str, str] = Field(default_factory=dict)
    # plain | warm | short → english description
    captions: dict[str, dict[str, str]] = Field(default_factory=dict)
    # tone → {en, rw} share captions cached for Share screen


class SceneImage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scene_style: str
    scene_label: str
    url: str
    thumbnail_url: str
    provenance: dict[str, Any]


class PriceNumbers(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount_minor: int
    currency: str
    confidence: str
    comparison_count: int
    sold_count: int
    median_minor: int
    closest_match_minor: int
    range_low_minor: int
    range_high_minor: int
    fee_minor: int
    payout_minor: int
    explanation: str


class VisionAnalyzer(Protocol):
    async def analyse(
        self, *, image_urls: list[str], hint: str | None
    ) -> VisionExtraction: ...


class Copywriter(Protocol):
    async def write_listing(
        self, *, extraction: VisionExtraction, hint: str | None, tone: str = "warm"
    ) -> ListingCopy: ...


class Translator(Protocol):
    async def translate_en_to_rw(self, text: str) -> str: ...


class SceneImageGenerator(Protocol):
    async def generate_scenes(
        self,
        *,
        source_image_url: str,
        scene_styles: list[str],
        aspect_ratio: str,
        item_hint: str,
    ) -> list[SceneImage]: ...


class ModerationClient(Protocol):
    async def moderate_images(
        self, *, image_urls: list[str], hint: str | None
    ) -> VisionExtraction | None:
        """Return a blocked VisionExtraction-like signal, or None if clean.

        Implementations may return a partial VisionExtraction with policy_blocked=True.
        """
        ...


class PriceExplainer(Protocol):
    async def explain(self, *, numbers: PriceNumbers, category: str) -> str: ...
