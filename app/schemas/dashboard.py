"""Dashboard wire schemas — mirror solai_web/src/types/dashboard.ts + money.ts."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

CurrencyCode = Literal["RWF", "UGX", "KES", "TZS"]
OrderStatus = Literal["held", "transit", "paid", "problem"]
ProductStatus = Literal["live", "oos", "draft"]
ShopPlan = Literal["free", "plus"]
OrderFilter = Literal["all", "held", "transit", "paid", "problem"]
NotificationKind = Literal["berry", "sea", "clay"]

DEFAULT_ORDER_PAGE_SIZE = 20
HOME_SPARKLINE = [42, 58, 35, 70, 64, 88, 52]
HOME_SPARKLINE_HIGHLIGHT = 5


class Money(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amountMinor: int
    currency: CurrencyCode


class DashboardShop(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    draftId: str
    name: str
    slug: str
    city: str
    currency: CurrencyCode
    plan: ShopPlan
    lang: str
    walletLabel: str
    walletMasked: str
    holderName: str
    deliveryEnabled: bool
    pickupEnabled: bool
    notifySms: bool
    notifyWa: bool
    availableBalance: Money


class DashboardProduct(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    price: Money
    stock: int
    status: ProductStatus
    views: int
    sold: int
    palette: int
    description: str


class DashboardOrder(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    buyerName: str
    buyerArea: str
    productId: str
    qty: int
    item: Money
    delivery: Money
    fee: Money
    disbursement: Money
    status: OrderStatus
    whenLabel: str
    courierLabel: str
    deliveryCode: str
    settledSeconds: int | None = None
    problemReason: str | None = None


class DashboardPayout(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    whenLabel: str
    amount: Money
    orderId: str
    settledSeconds: int


class NotificationSubject(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["order", "product", "money", "grow", "settings"]
    orderId: str | None = None
    productId: str | None = None


class DashboardNotification(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    subtitle: str
    subject: NotificationSubject
    kind: NotificationKind
    read: bool


class OrderListQuery(BaseModel):
    filter: OrderFilter = "all"
    q: str | None = None
    page: int = 1
    pageSize: int = DEFAULT_ORDER_PAGE_SIZE


class OrderListResult(BaseModel):
    rows: list[DashboardOrder]
    total: int
    page: int
    pageSize: int
    counts: dict[str, int]


class HomeKpis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    viewsWeek: int
    viewsDeltaPct: int
    ordersTotal: int
    ordersDelta: int
    delivered: int
    problems: int


class SellerScore(BaseModel):
    model_config = ConfigDict(extra="forbid")

    deliveredConfirmed: int
    deliveredTarget: int
    holdProgressPct: int
    ordersUntilShorterHold: int


class HomeSnapshot(BaseModel):
    shop: DashboardShop
    availableBalance: Money
    heldBalance: Money
    needsYouOrder: DashboardOrder | None
    recentOrders: list[DashboardOrder]
    kpis: HomeKpis
    sellerScore: SellerScore
    sparkline: list[int]
    sparklineHighlightIndex: int


class MoneySnapshot(BaseModel):
    shop: DashboardShop
    availableBalance: Money
    heldBalance: Money
    lifetimePaid: Money
    monthSales: Money
    payouts: list[DashboardPayout]
    plan: ShopPlan


class ReleaseOrderOk(BaseModel):
    ok: Literal[True] = True
    order: DashboardOrder
    payout: DashboardPayout


class ReleaseOrderFail(BaseModel):
    ok: Literal[False] = False
    error: Literal["not_found", "wrong_code", "not_releasable", "rate_limited"]
    retryAfterMs: int | None = None


ReleaseOrderResult = Annotated[ReleaseOrderOk | ReleaseOrderFail, Field(discriminator="ok")]


class SaveProductInput(BaseModel):
    id: str
    name: str
    priceMinor: int
    stock: int
    description: str
    onSale: bool


class SaveShopSettingsInput(BaseModel):
    name: str
    slug: str
    city: str
    lang: str
    deliveryEnabled: bool
    pickupEnabled: bool
    notifySms: bool
    notifyWa: bool


class StartBoostInput(BaseModel):
    productId: str
    budgetMinor: int


class ReleaseOrderRequest(BaseModel):
    code: str


class ReportProblemRequest(BaseModel):
    reason: str


class SwitchPlanRequest(BaseModel):
    plan: ShopPlan
