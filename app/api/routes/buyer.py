"""Public buyer storefront + checkout/payment routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from pydantic import TypeAdapter
from redis.asyncio import Redis

from app.api.deps import DbSession
from app.payments.provider import get_payment_provider
from app.schemas.buyer import (
    AddDisputeDetailBody,
    BuyerCheckoutPage,
    BuyerCheckoutSession,
    BuyerOrder,
    BuyerProductPage,
    BuyerShopPage,
    ConfirmReceivedInput,
    CreateCheckoutSessionInput,
    CreateCheckoutSessionResult,
    NotifyRestockInput,
    PlaceBuyerOrderInput,
    PlaceBuyerOrderResult,
    RateOrderBody,
    ReportBuyerProblemInput,
    ReportListingInput,
    ReportListingResult,
    StartMomoPaymentResult,
)
from app.services.buyer import BuyerService

router = APIRouter(prefix="/v1/buyer", tags=["buyer"])

_checkout_adapter: TypeAdapter[CreateCheckoutSessionResult] = TypeAdapter(
    CreateCheckoutSessionResult
)
_place_adapter: TypeAdapter[PlaceBuyerOrderResult] = TypeAdapter(PlaceBuyerOrderResult)
_momo_adapter: TypeAdapter[StartMomoPaymentResult] = TypeAdapter(StartMomoPaymentResult)


def _redis(request: Request) -> Redis:
    return request.app.state.redis


def _svc(session: DbSession, request: Request) -> BuyerService:
    return BuyerService(session, _redis(request), get_payment_provider())


@router.get("/shops/{slug}", response_model=BuyerShopPage | None)
async def get_shop(slug: str, session: DbSession, request: Request) -> Any:
    return await _svc(session, request).get_shop_by_slug(slug)


@router.get("/shops/{slug}/products/{product_id}")
async def get_product(
    slug: str, product_id: str, session: DbSession, request: Request
) -> Any:
    return await _svc(session, request).get_product(slug, product_id)


@router.get("/shops/{slug}/products/{product_id}/or-gone")
async def get_product_or_gone(
    slug: str, product_id: str, session: DbSession, request: Request
) -> Any:
    return await _svc(session, request).get_product_or_gone(slug, product_id)


@router.post("/checkout-sessions")
async def create_checkout_session(
    body: CreateCheckoutSessionInput, session: DbSession, request: Request
) -> Any:
    result = await _svc(session, request).create_checkout_session(body)
    return _checkout_adapter.validate_python(result.model_dump(mode="json"))


@router.get("/checkout-sessions/{session_id}", response_model=BuyerCheckoutSession | None)
async def get_checkout_session(
    session_id: str, session: DbSession, request: Request
) -> Any:
    return await _svc(session, request).get_checkout_session(session_id)


@router.get("/shops/{slug}/checkout/{session_id}", response_model=BuyerCheckoutPage | None)
async def get_checkout_page(
    slug: str, session_id: str, session: DbSession, request: Request
) -> Any:
    return await _svc(session, request).get_checkout_page(slug, session_id)


@router.post("/notify-restock")
async def notify_restock(
    body: NotifyRestockInput, session: DbSession, request: Request
) -> Any:
    return await _svc(session, request).notify_restock(body)


@router.post("/report-listing", response_model=ReportListingResult)
async def report_listing(
    body: ReportListingInput, session: DbSession, request: Request
) -> Any:
    result = await _svc(session, request).report_listing(body)
    if isinstance(result, dict):
        return ReportListingResult()
    return result


@router.post("/payments/momo/start")
async def start_momo(
    body: PlaceBuyerOrderInput, session: DbSession, request: Request
) -> Any:
    result = await _svc(session, request).start_momo_payment(body)
    return _momo_adapter.validate_python(result.model_dump(mode="json"))


@router.post("/payments/momo/cancel/{session_id}")
async def cancel_momo(
    session_id: str, session: DbSession, request: Request
) -> dict[str, Any]:
    return await _svc(session, request).cancel_momo_payment(session_id)


@router.post("/payments/confirm")
async def confirm_payment(
    body: PlaceBuyerOrderInput, session: DbSession, request: Request
) -> Any:
    result = await _svc(session, request).confirm_payment(body)
    return _place_adapter.validate_python(result.model_dump(mode="json"))


@router.post("/orders/cod")
async def place_cod(
    body: PlaceBuyerOrderInput, session: DbSession, request: Request
) -> Any:
    result = await _svc(session, request).place_cod_order(body)
    return _place_adapter.validate_python(result.model_dump(mode="json"))


@router.get("/orders/{order_id}", response_model=BuyerOrder | None)
async def get_order(order_id: str, session: DbSession, request: Request) -> Any:
    return await _svc(session, request).get_order(order_id)


@router.post("/orders/confirm-received")
async def confirm_received(
    body: ConfirmReceivedInput, session: DbSession, request: Request
) -> Any:
    return await _svc(session, request).confirm_received(body)


@router.post("/orders/report-problem")
async def report_problem(
    body: ReportBuyerProblemInput, session: DbSession, request: Request
) -> Any:
    return await _svc(session, request).report_problem(body)


@router.post("/orders/{order_id}/cancel")
async def cancel_held(
    order_id: str, session: DbSession, request: Request
) -> Any:
    return await _svc(session, request).cancel_held_order(order_id)


@router.post("/orders/{order_id}/rate")
async def rate_order(
    order_id: str, body: RateOrderBody, session: DbSession, request: Request
) -> Any:
    return await _svc(session, request).rate_order(order_id, body.rating)


@router.post("/orders/{order_id}/dispute-detail")
async def dispute_detail(
    order_id: str, body: AddDisputeDetailBody, session: DbSession, request: Request
) -> Any:
    return await _svc(session, request).add_dispute_detail(order_id, body.detail)


@router.post("/orders/{order_id}/courier-collected")
async def courier_collected(
    order_id: str, session: DbSession, request: Request
) -> Any:
    return await _svc(session, request).mark_courier_collected(order_id)
