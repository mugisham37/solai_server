"""Buyer wire schemas — mirror solai_web/src/types/buyer.ts exactly."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

CurrencyCode = Literal["RWF", "UGX", "KES", "TZS"]

BuyerListingStatus = Literal["live", "oos", "removed"]
BuyerImageKind = Literal["own", "ai"]
BuyerPaymentMethod = Literal["mtn", "airtel", "cod", "card"]
BuyerDeliveryMode = Literal["deliver", "pickup"]
BuyerOrderStatus = Literal["held", "transit", "done", "disputed", "refunded"]
BuyerOrderEventTone = Literal["ok", "hold", "wait", "bad"]
BuyerRating = Literal["good", "late", "bad"]
BuyerProblemReason = Literal[
    "neverArrived",
    "notAsDescribed",
    "damaged",
    "missing",
    "codeEarly",
]
ReportListingReason = Literal[
    "counterfeit",
    "stolenPhotos",
    "misleading",
    "illegal",
    "other",
]

CHECKOUT_SESSION_TTL_MS = 30 * 60 * 1000
MOMO_TIMEOUT_SECONDS = 119


class Money(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amountMinor: int
    currency: CurrencyCode


class BuyerProductImage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: BuyerImageKind
    label: str
    palette: int
    beads: int


class BuyerDeliveryArea(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    label: str
    fee: Money


class BuyerSellerRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    initials: str
    sellingSinceLabel: str
    deliveredLabel: str
    confirmedPctLabel: str
    shipsLabel: str
    repliesLabel: str
    isNewerSeller: bool
    verifiedWallet: bool


class BuyerConfirmedDelivery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    buyerInitial: str
    area: str
    whenLabel: str


class BuyerShop(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    slug: str
    city: str
    currency: CurrencyCode
    tagline: str
    whatsappPrefillName: str
    seller: BuyerSellerRecord
    recentDeliveries: list[BuyerConfirmedDelivery]
    deliveryAreas: list[BuyerDeliveryArea]
    deliveryFrom: Money


class BuyerProduct(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    shopId: str
    title: str
    eyebrow: str
    description: str
    price: Money
    stock: int
    status: BuyerListingStatus
    variants: list[str]
    images: list[BuyerProductImage]
    shortLabel: str
    # assumed default — confirm before public launch (§10: description-only
    # drafts may reach the draft/live/share screens, but orders stay blocked
    # until a real seller photo exists — folded into _is_purchasable).
    hasOriginalPhoto: bool


class BuyerCatalogueItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    price: Money
    status: BuyerListingStatus
    palette: int


class BuyerCheckoutSession(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    slug: str
    productId: str
    variant: str
    qty: int
    areaId: str
    ship: Money
    itemUnit: Money
    createdAt: int
    expiresAt: int


class CreateCheckoutSessionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str
    productId: str
    variant: str
    qty: int
    areaId: str


class CreateCheckoutSessionOk(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[True] = True
    sessionId: str
    checkoutPath: str


class CreateCheckoutSessionFail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[False] = False
    reason: Literal["not_found", "oos", "removed", "invalid"]


CreateCheckoutSessionResult = Annotated[
    CreateCheckoutSessionOk | CreateCheckoutSessionFail,
    Field(discriminator="ok"),
]

# Aliases used by BuyerService
CreateCheckoutOk = CreateCheckoutSessionOk
CreateCheckoutFail = CreateCheckoutSessionFail


class NotifyRestockInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str
    productId: str
    phoneDigits: str


class NotifyRestockOk(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[True] = True


class NotifyRestockFail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[False] = False
    reason: Literal["invalid_phone", "not_found"]


NotifyRestockResult = Annotated[
    NotifyRestockOk | NotifyRestockFail,
    Field(discriminator="ok"),
]


class ReportListingInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str
    productId: str
    reason: ReportListingReason


class ReportListingResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[True] = True


class BuyerOrderEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    subtitle: str
    whenLabel: str
    tone: BuyerOrderEventTone


class BuyerCourier(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    initials: str
    vehicleLabel: str
    collectedLabel: str
    etaLabel: str
    trackPct: int


class BuyerDispute(BaseModel):
    model_config = ConfigDict(extra="forbid")

    caseId: str
    reason: str
    slaDeadlineAt: int
    detail: str | None = None


class BuyerRefund(BaseModel):
    model_config = ConfigDict(extra="forbid")

    toLabel: str
    sentLabel: str
    arrivesLabel: str


class BuyerOrder(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    slug: str
    productId: str
    productTitle: str
    shortLabel: str
    variant: str
    qty: int
    item: Money
    delivery: Money
    total: Money
    status: BuyerOrderStatus
    deliveryCode: str
    buyerName: str
    buyerPhone: str
    buyerPhoneMasked: str
    deliveryMode: BuyerDeliveryMode
    areaId: str
    areaLabel: str
    landmark: str
    paymentMethod: BuyerPaymentMethod
    payPhone: str
    paymentLabel: str
    sellerName: str
    sellerFirstName: str
    palette: int
    beads: int
    createdAt: int
    events: list[BuyerOrderEvent]
    deliveryWindowTitle: str = "Today, between 2pm and 6pm"
    deliveryWindowNote: str = ""
    courier: BuyerCourier | None = None
    dispute: BuyerDispute | None = None
    refund: BuyerRefund | None = None
    rating: BuyerRating | None = None
    codeAcceptedLabel: str | None = None
    sellerSuspended: bool | None = None


class ConfirmReceivedInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    orderId: str
    phoneLast4: str


class ConfirmReceivedOk(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[True] = True


class ConfirmReceivedFail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[False] = False
    reason: Literal["not_found", "invalid", "wrong_phone", "bad_status"]


ConfirmReceivedResult = Annotated[
    ConfirmReceivedOk | ConfirmReceivedFail,
    Field(discriminator="ok"),
]


class ReportBuyerProblemInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    orderId: str
    reason: BuyerProblemReason


class ReportBuyerProblemOk(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[True] = True
    caseId: str


class ReportBuyerProblemFail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[False] = False
    reason: Literal["not_found", "bad_status"]


ReportBuyerProblemResult = Annotated[
    ReportBuyerProblemOk | ReportBuyerProblemFail,
    Field(discriminator="ok"),
]


class CancelHeldOrderOk(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[True] = True


class CancelHeldOrderFail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[False] = False
    reason: Literal["not_found", "bad_status"]


CancelHeldOrderResult = Annotated[
    CancelHeldOrderOk | CancelHeldOrderFail,
    Field(discriminator="ok"),
]


class RateOrderOk(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[True] = True


class RateOrderFail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[False] = False
    reason: Literal["not_found", "bad_status"]


RateOrderResult = Annotated[RateOrderOk | RateOrderFail, Field(discriminator="ok")]


class AddDisputeDetailOk(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[True] = True


class AddDisputeDetailFail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[False] = False
    reason: Literal["not_found", "bad_status"]


AddDisputeDetailResult = Annotated[
    AddDisputeDetailOk | AddDisputeDetailFail,
    Field(discriminator="ok"),
]


class AdvanceOrderOk(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[True] = True


class AdvanceOrderFail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[False] = False
    reason: Literal["not_found", "bad_status"]


AdvanceOrderResult = Annotated[
    AdvanceOrderOk | AdvanceOrderFail,
    Field(discriminator="ok"),
]


class PlaceBuyerOrderInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sessionId: str
    buyerName: str
    buyerPhone: str
    deliveryMode: BuyerDeliveryMode
    areaId: str
    landmark: str
    paymentMethod: BuyerPaymentMethod
    payPhone: str


class PlaceBuyerOrderOk(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[True] = True
    orderId: str
    orderPath: str


class PlaceBuyerOrderFail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[False] = False
    reason: Literal[
        "session_expired",
        "oos",
        "invalid",
        "not_found",
        "rate_limited",
    ]


PlaceBuyerOrderResult = Annotated[
    PlaceBuyerOrderOk | PlaceBuyerOrderFail,
    Field(discriminator="ok"),
]

PlaceOrderOk = PlaceBuyerOrderOk
PlaceOrderFail = PlaceBuyerOrderFail


class StartMomoPaymentOk(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[True] = True
    promptPhone: str


class StartMomoPaymentFail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[False] = False
    reason: Literal[
        "session_expired",
        "oos",
        "invalid",
        "not_found",
        "rate_limited",
    ]


StartMomoPaymentResult = Annotated[
    StartMomoPaymentOk | StartMomoPaymentFail,
    Field(discriminator="ok"),
]

StartMomoOk = StartMomoPaymentOk
StartMomoFail = StartMomoPaymentFail


class BuyerCheckoutPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shop: BuyerShop
    product: BuyerProduct
    session: BuyerCheckoutSession


class BuyerShopPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shop: BuyerShop
    catalogue: list[BuyerCatalogueItem]
    liveCount: int


class BuyerProductPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    shop: BuyerShop
    product: BuyerProduct
    catalogue: list[BuyerCatalogueItem]


class BuyerProductOrGoneProduct(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["product"] = "product"
    page: BuyerProductPage


class BuyerProductOrGoneGone(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["gone"] = "gone"
    shop: BuyerShop
    catalogue: list[BuyerCatalogueItem]


BuyerProductOrGone = Annotated[
    BuyerProductOrGoneProduct | BuyerProductOrGoneGone,
    Field(discriminator="kind"),
]


class RateOrderBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rating: BuyerRating


class AddDisputeDetailBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    detail: str


DEFAULT_DELIVERY_AREAS: list[dict] = [
    {"id": "kimironko", "label": "Kimironko", "feeMinor": 1200},
    {"id": "nyamirambo", "label": "Nyamirambo", "feeMinor": 1200},
    {"id": "kacyiru", "label": "Kacyiru", "feeMinor": 1500},
    {"id": "remera", "label": "Remera", "feeMinor": 1500},
    {"id": "outside", "label": "Outside Kigali", "feeMinor": 2500},
    {"id": "pickup", "label": "I'll collect it myself", "feeMinor": 0},
]

PROBLEM_COPY: dict[str, str] = {
    "neverArrived": "It never arrived.",
    "notAsDescribed": "It arrived but it is not what was described.",
    "damaged": "It arrived damaged.",
    "missing": "Part of the order is missing.",
    "codeEarly": "Someone asked me for my code before delivery.",
}

SCENE_LABELS: dict[str, str] = {
    "clean-white": "Styled · clean white",
    "market-stall": "Styled · market stall",
    "on-the-wrist": "Styled · on the wrist",
    "flat-lay": "Styled · flat lay",
    "outdoors-kigali": "Styled · outdoors",
    "held-in-hand": "Styled · held in hand",
}
