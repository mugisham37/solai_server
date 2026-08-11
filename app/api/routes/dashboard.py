from fastapi import APIRouter, Query, Request
from pydantic import TypeAdapter

from app.api.deps import DbSession, RedisDep, ShopId
from app.schemas.dashboard import (
    DashboardNotification,
    DashboardOrder,
    DashboardProduct,
    DashboardShop,
    HomeSnapshot,
    MoneySnapshot,
    OrderListQuery,
    OrderListResult,
    ReleaseOrderRequest,
    ReleaseOrderResult,
    ReportProblemRequest,
    SaveProductInput,
    SaveShopSettingsInput,
    StartBoostInput,
    SwitchPlanRequest,
)
from app.services.dashboard import DashboardService

router = APIRouter(prefix="/v1/dashboard", tags=["dashboard"])

_release_adapter: TypeAdapter[ReleaseOrderResult] = TypeAdapter(ReleaseOrderResult)


def _svc(session: DbSession, shop_id: ShopId, redis: RedisDep) -> DashboardService:
    return DashboardService(session, shop_id, redis)


@router.get("/shop", response_model=DashboardShop)
async def get_shop(session: DbSession, shop_id: ShopId, redis: RedisDep) -> DashboardShop:
    return await _svc(session, shop_id, redis).get_shop()


@router.get("/products", response_model=list[DashboardProduct])
async def get_products(
    session: DbSession, shop_id: ShopId, redis: RedisDep
) -> list[DashboardProduct]:
    return await _svc(session, shop_id, redis).get_products()


@router.get("/products/{product_id}", response_model=DashboardProduct | None)
async def get_product(
    product_id: str, session: DbSession, shop_id: ShopId, redis: RedisDep
) -> DashboardProduct | None:
    return await _svc(session, shop_id, redis).get_product(product_id)


@router.get("/orders", response_model=OrderListResult)
async def get_orders(
    session: DbSession,
    shop_id: ShopId,
    redis: RedisDep,
    filter: str = Query(default="all"),
    q: str | None = None,
    page: int = 1,
    pageSize: int = 20,
) -> OrderListResult:
    return await _svc(session, shop_id, redis).get_orders(
        OrderListQuery(filter=filter, q=q, page=page, pageSize=pageSize)  # type: ignore[arg-type]
    )


@router.get("/orders/{order_id}", response_model=DashboardOrder | None)
async def get_order(
    order_id: str, session: DbSession, shop_id: ShopId, redis: RedisDep
) -> DashboardOrder | None:
    return await _svc(session, shop_id, redis).get_order(order_id)


@router.get("/payouts")
async def get_payouts(session: DbSession, shop_id: ShopId, redis: RedisDep):
    return await _svc(session, shop_id, redis).get_payouts()


@router.get("/notifications", response_model=list[DashboardNotification])
async def get_notifications(
    session: DbSession, shop_id: ShopId, redis: RedisDep
) -> list[DashboardNotification]:
    return await _svc(session, shop_id, redis).get_notifications()


@router.get("/home", response_model=HomeSnapshot)
async def get_home(session: DbSession, shop_id: ShopId, redis: RedisDep) -> HomeSnapshot:
    return await _svc(session, shop_id, redis).get_home_snapshot()


@router.get("/money", response_model=MoneySnapshot)
async def get_money(session: DbSession, shop_id: ShopId, redis: RedisDep) -> MoneySnapshot:
    return await _svc(session, shop_id, redis).get_money_snapshot()


@router.get("/needs-you-count")
async def get_needs_you_count(
    session: DbSession, shop_id: ShopId, redis: RedisDep
) -> dict[str, int]:
    return {"count": await _svc(session, shop_id, redis).get_needs_you_count()}


@router.get("/search")
async def search(q: str, session: DbSession, shop_id: ShopId, redis: RedisDep):
    return await _svc(session, shop_id, redis).search(q)


@router.post("/orders/{order_id}/release")
async def release_order(
    order_id: str,
    body: ReleaseOrderRequest,
    request: Request,
    session: DbSession,
    shop_id: ShopId,
    redis: RedisDep,
) -> ReleaseOrderResult:
    ip = request.client.host if request.client else None
    result = await _svc(session, shop_id, redis).release_order(order_id, body.code, ip=ip)
    return _release_adapter.validate_python(result.model_dump(mode="json"))


@router.post("/orders/{order_id}/problem")
async def report_problem(
    order_id: str,
    body: ReportProblemRequest,
    session: DbSession,
    shop_id: ShopId,
    redis: RedisDep,
):
    return await _svc(session, shop_id, redis).report_order_problem(order_id, body.reason)


@router.put("/products")
async def save_product(
    body: SaveProductInput, session: DbSession, shop_id: ShopId, redis: RedisDep
):
    return await _svc(session, shop_id, redis).save_product(body)


@router.delete("/products/{product_id}")
async def delete_product(
    product_id: str, session: DbSession, shop_id: ShopId, redis: RedisDep
):
    return await _svc(session, shop_id, redis).delete_product(product_id)


@router.put("/settings")
async def save_settings(
    body: SaveShopSettingsInput, session: DbSession, shop_id: ShopId, redis: RedisDep
):
    return await _svc(session, shop_id, redis).save_shop_settings(body)


@router.post("/plan")
async def switch_plan(
    body: SwitchPlanRequest, session: DbSession, shop_id: ShopId, redis: RedisDep
):
    return await _svc(session, shop_id, redis).switch_plan(body.plan)


@router.post("/boost")
async def start_boost(
    body: StartBoostInput, session: DbSession, shop_id: ShopId, redis: RedisDep
):
    return await _svc(session, shop_id, redis).start_boost(body.productId, body.budgetMinor)
