"""Generation wire schemas — mirror solai_web/src/types/generation.ts."""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.draft import Draft, SceneStyle


class GenerationStageEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["stage"] = "stage"
    stageId: str
    label: str
    subLabel: str
    index: int
    total: int


class GenerationProgressEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["progress"] = "progress"
    progress: int = Field(ge=0, le=100)


class GenerationAllowanceEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["allowance"] = "allowance"
    remaining: int = Field(ge=0)


GenerationStreamEvent = Annotated[
    GenerationStageEvent | GenerationProgressEvent | GenerationAllowanceEvent,
    Field(discriminator="type"),
]


class AnalyseAndBuildInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    imageUrls: list[str]
    hint: str | None = None
    descriptionOnly: bool | None = None
    draftId: str | None = None
    sceneStyles: list[SceneStyle] | None = None
    aspectRatio: Literal["1:1", "4:5"] | None = None
    idempotencyKey: str | None = None


class OutcomeDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outcome: Literal["draft"] = "draft"
    draft: Draft
    allowanceRemaining: int = Field(ge=0)


class OutcomeUnclear(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outcome: Literal["unclear"] = "unclear"
    imageUrl: str
    issues: list[str]


class OutcomeBlocked(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outcome: Literal["blocked"] = "blocked"
    reason: str
    rule: str


class OutcomeError(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outcome: Literal["error"] = "error"
    message: str
    chargedAllowance: bool


AnalyseAndBuildResult = Annotated[
    OutcomeDraft | OutcomeUnclear | OutcomeBlocked | OutcomeError,
    Field(discriminator="outcome"),
]


class RegenerateScenesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    draft: Draft
    sceneStyles: list[SceneStyle]
    aspectRatio: Literal["1:1", "4:5"]
    idempotencyKey: str | None = None


class RewriteDescriptionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    draft: Draft
    tone: Literal["plain", "warm", "short"]
    locale: str
    idempotencyKey: str | None = None


class RewriteDescriptionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: dict[str, str]
    allowanceRemaining: int = Field(ge=0)


class RegenerateScenesResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    images: list[dict[str, Any]]
    allowanceRemaining: int = Field(ge=0)


GENERATION_STAGES: tuple[dict[str, str], ...] = (
    {
        "id": "read",
        "label": "Reading your photo",
        "subLabel": "Identifying the item, the material and the colour",
    },
    {
        "id": "write",
        "label": "Writing the listing",
        "subLabel": "In English and Kinyarwanda, from what it can see",
    },
    {
        "id": "scenes",
        "label": "Generating five scenes",
        "subLabel": "Your item, placed in settings buyers respond to",
    },
    {
        "id": "price",
        "label": "Checking Kigali prices",
        "subLabel": "Comparing similar listings from the last 90 days",
    },
    {
        "id": "link",
        "label": "Reserving your shop link",
        "subLabel": "Holding a shop link for you",
    },
)

SCENE_LABELS: dict[str, str] = {
    "clean-white": "Clean white",
    "market-stall": "Market stall",
    "on-the-wrist": "On the wrist",
    "flat-lay": "Flat lay",
    "outdoors-kigali": "Outdoors",
    "held-in-hand": "Held in hand",
}
