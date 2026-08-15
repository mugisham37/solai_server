from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

CurrencyCode = Literal["RWF", "UGX", "KES", "TZS"]
PriceConfidence = Literal["high", "medium", "low"]
Condition = Literal["new", "used-good", "used-fair"]
AspectRatio = Literal["1:1", "4:5"]
SceneStyle = Literal[
    "clean-white",
    "market-stall",
    "on-the-wrist",
    "flat-lay",
    "outdoors-kigali",
    "held-in-hand",
]
CategoryLabel = Literal[
    "Jewellery · handmade",
    "Repairs · service",
    "Food · made to order",
    "Clothing · resale",
    "Beauty · service",
    "Creative · service",
    "Classes · booking",
    "General goods",
]

ALLOWED_UPLOAD_EXTENSIONS = frozenset(
    {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
)
ALLOWED_UPLOAD_CONTENT_TYPES = frozenset(
    {
        "image/jpeg",
        "image/png",
        "image/webp",
        "image/heic",
        "image/heif",
    }
)


class ProvenanceMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")

    generator: str
    model: str
    timestamp: str
    parameters: dict[str, Any]
    c2paManifest: str | None = None
    signature: str


class DraftOriginalImage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    kind: Literal["original"] = "original"
    locked: Literal[True] = True
    url: str
    thumbnailUrl: str
    originalFileSize: float = Field(ge=0)
    compressedFileSize: float = Field(ge=0)
    fileName: str
    exifApplied: bool
    galleryOrder: int


class DraftGeneratedImage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    kind: Literal["generated"] = "generated"
    locked: Literal[False] = False
    url: str
    thumbnailUrl: str
    sceneLabel: str
    provenanceMetadata: ProvenanceMetadata
    galleryOrder: int


class DraftImageCollection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    original: DraftOriginalImage
    additionalOriginals: list[DraftOriginalImage] = Field(default_factory=list)
    generated: list[DraftGeneratedImage] = Field(default_factory=list)

    @property
    def original_count(self) -> int:
        return 1 + len(self.additionalOriginals)


class PriceSuggestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amountMinor: int = Field(gt=0)
    currency: CurrencyCode
    confidence: PriceConfidence
    comparisonCount: int = Field(ge=0)
    soldCount: int = Field(ge=0)
    medianMinor: int = Field(ge=0)
    closestMatchMinor: int = Field(ge=0)
    rangeLowMinor: int = Field(ge=0)
    rangeHighMinor: int = Field(ge=0)
    explanation: str
    feeMinor: int = Field(ge=0)
    payoutMinor: int = Field(ge=0)


class Draft(BaseModel):
    """Wire-shaped Draft — field names match solai_web/src/types/build.ts exactly."""

    model_config = ConfigDict(extra="forbid")

    id: str
    images: DraftImageCollection
    title: dict[str, str]
    description: dict[str, str]
    price: PriceSuggestion
    category: CategoryLabel
    stock: int = Field(ge=0)
    madeToOrder: bool
    variants: list[str]
    condition: Condition
    leadTimeDays: int = Field(ge=0)
    weightGrams: float = Field(ge=0)
    courierEnabled: bool
    pickupEnabled: bool
    coverImageId: str
    sceneStyles: list[SceneStyle]
    aspectRatio: AspectRatio
    createdAt: str
    updatedAt: str

    @field_validator("images")
    @classmethod
    def original_must_be_locked(cls, value: DraftImageCollection) -> DraftImageCollection:
        if value.original.locked is not True:
            raise ValueError("Original must stay locked")
        for img in value.additionalOriginals:
            if img.locked is not True:
                raise ValueError("Additional originals must stay locked")
        return value


class CreateDraftResponse(BaseModel):
    draftId: str


class DraftResponse(BaseModel):
    draft: Draft


class PutDraftRequest(BaseModel):
    draft: Draft


class OkResponse(BaseModel):
    ok: Literal[True] = True


class UploadUrlRequest(BaseModel):
    fileName: str | None = None
    contentType: str | None = None
    fileSize: int | None = Field(default=None, ge=1)


class UploadUrlResponse(BaseModel):
    uploadUrl: str
    publicUrl: str


class ErrorResponse(BaseModel):
    error: str
    code: str | None = None


PLACEHOLDER_SVG = (
    "data:image/svg+xml,"
    + "%3Csvg%20xmlns%3D%27http%3A%2F%2Fwww.w3.org%2F2000%2Fsvg%27%20viewBox%3D%270%200%201%201%27%2F%3E"
)


SIDECAR_PREFIX = "_"


def payload_sidecars(payload: Any) -> dict[str, Any]:
    """Underscore-prefixed keys stored next to a Draft in the same JSONB blob.

    `_shareCaptions` is the current one: generation produces it, share consumes
    it, and it is deliberately not part of the wire Draft.
    """
    if not isinstance(payload, dict):
        return {}
    return {k: v for k, v in payload.items() if k.startswith(SIDECAR_PREFIX)}


def draft_from_payload(payload: Any) -> Draft:
    """Read a stored draft/product payload, tolerating sidecar keys.

    `Draft` forbids extras so the wire contract stays exact, which means the
    stored blob cannot be validated directly once a sidecar is present.
    """
    if isinstance(payload, dict):
        payload = {k: v for k, v in payload.items() if not k.startswith(SIDECAR_PREFIX)}
    return Draft.model_validate(payload)


def draft_to_payload(
    draft: Draft,
    *,
    existing: Any = None,
    sidecars: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Serialise a Draft for storage, carrying sidecars from `existing` across
    so an unrelated write (autosave, rewrite) cannot silently drop them."""
    payload: dict[str, Any] = draft.model_dump(mode="json")
    payload.update(payload_sidecars(existing))
    if sidecars:
        payload.update(sidecars)
    return payload


def empty_draft_skeleton(draft_id: str) -> Draft:
    """Minimal valid Draft created at session start (pre-generation)."""
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    original = DraftOriginalImage(
        id=f"{draft_id}-orig",
        locked=True,
        url=PLACEHOLDER_SVG,
        thumbnailUrl=PLACEHOLDER_SVG,
        originalFileSize=0,
        compressedFileSize=0,
        fileName="placeholder.svg",
        exifApplied=False,
        galleryOrder=0,
    )
    return Draft(
        id=draft_id,
        images=DraftImageCollection(original=original, additionalOriginals=[], generated=[]),
        title={"en": "", "rw": ""},
        description={"en": "", "rw": ""},
        price=PriceSuggestion(
            amountMinor=1,
            currency="RWF",
            confidence="low",
            comparisonCount=0,
            soldCount=0,
            medianMinor=0,
            closestMatchMinor=0,
            rangeLowMinor=0,
            rangeHighMinor=0,
            explanation="",
            feeMinor=0,
            payoutMinor=1,
        ),
        category="General goods",
        stock=1,
        madeToOrder=False,
        variants=[],
        condition="new",
        leadTimeDays=0,
        weightGrams=0,
        courierEnabled=True,
        pickupEnabled=True,
        coverImageId=original.id,
        sceneStyles=["clean-white", "market-stall", "on-the-wrist", "flat-lay", "outdoors-kigali"],
        aspectRatio="1:1",
        createdAt=now,
        updatedAt=now,
    )
