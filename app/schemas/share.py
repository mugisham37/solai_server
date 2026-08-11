"""Share wire schemas — mirror solai_web/src/types/share.ts."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

CaptionLanguage = Literal["en", "rw"]
CaptionTone = Literal["friendly", "short", "offer"]
ChecklistId = Literal["family", "customer", "group", "reposter", "status"]

CHECKLIST_IDS: tuple[ChecklistId, ...] = (
    "family",
    "customer",
    "group",
    "reposter",
    "status",
)


class ShareProductSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    priceMinor: int
    currency: Literal["RWF", "UGX", "KES", "TZS"]


class CaptionSet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    en: dict[str, str]
    rw: dict[str, str]


class ShareSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shopName: str
    shopSlug: str
    shopUrl: str
    shopHost: str
    city: str
    product: ShareProductSummary
    captions: dict[str, dict[str, str]]


class ChecklistState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    family: bool = False
    customer: bool = False
    group: bool = False
    reposter: bool = False
    status: bool = False


class ShareData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: ShareSummary
    checklist: ChecklistState


class SetChecklistRequest(BaseModel):
    id: ChecklistId
    checked: bool


EMPTY_CHECKLIST = ChecklistState()
