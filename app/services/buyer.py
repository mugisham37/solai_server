"""Buyer storefront — public shop/product, Redis checkout, MoMo/COD orders."""

from __future__ import annotations

import asyncio
import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import new_id
from app.models.buyer import ListingReportRow, RestockNotifyRow
from app.models.order import OrderEventRow, OrderRow, PayoutRow
from app.models.publish import ProductRow, SlugHistoryRow
from app.models.shop import ShopRow
from app.payments.fake import FakePaymentProvider, PaymentProvider
from app.schemas.buyer import (
    CHECKOUT_SESSION_TTL_MS,
    DEFAULT_DELIVERY_AREAS,
    MOMO_TIMEOUT_SECONDS,
    BuyerCatalogueItem,
    BuyerCheckoutPage,
    BuyerCheckoutSession,
    BuyerDeliveryArea,
    BuyerOrder,
    BuyerOrderEvent,
    BuyerProduct,
    BuyerProductImage,
    BuyerProductPage,
    BuyerSellerRecord,
    BuyerShop,
    BuyerShopPage,
    ConfirmReceivedInput,
    CreateCheckoutFail,
    CreateCheckoutOk,
    CreateCheckoutSessionInput,
    CreateCheckoutSessionResult,
    Money,
    NotifyRestockInput,
    PlaceBuyerOrderInput,
    PlaceBuyerOrderResult,
    PlaceOrderFail,
    PlaceOrderOk,
    ReportBuyerProblemInput,
    ReportListingInput,
    StartMomoFail,
    StartMomoOk,
    StartMomoPaymentResult,
)
from app.schemas.draft import draft_from_payload, draft_to_payload
from app.services.ledger import append_ledger

CHECKOUT_KEY = "buyer:checkout:{id}"
RESERVE_KEY = "buyer:reserve:{id}"
MOMO_KEY = "buyer:momo:{id}"
MOMO_BY_REF_KEY = "buyer:momo_ref:{ref}"
MOMO_RL_KEY = "buyer:momo_rl:{id}"
RESERVE_LOCK_KEY = "buyer:reserve-lock:{product_id}"
RESERVE_LOCK_TTL_SECONDS = 5
RESERVE_LOCK_MAX_WAIT_SECONDS = 2.0
RESERVE_LOCK_RETRY_SECONDS = 0.05

PROBLEM_COPY = {
    "neverArrived": "Never arrived",
    "notAsDescribed": "Not as described",
    "damaged": "Arrived damaged",
    "missing": "Missing parts / incomplete",
    "codeEarly": "Seller asked for the code early",
}

PAYMENT_LABELS = {
    "mtn": "MTN MoMo",
    "airtel": "Airtel Money",
    "cod": "Cash on delivery",
    "card": "Card",
}


def _money(amount: int, currency: str) -> Money:
    return Money(amountMinor=amount, currency=currency)  # type: ignore[arg-type]


def _digits(value: str) -> str:
    return "".join(c for c in value if c.isdigit())


def _mask_phone(digits: str) -> str:
    if len(digits) < 4:
        return digits
    return f"+*** *** *{digits[-3:]}"


def _time_label() -> str:
    return datetime.now(timezone.utc).strftime("%H:%M")


def _initials(name: str) -> str:
    parts = [p for p in name.strip().split() if p]
    if not parts:
        return "S"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[-1][0]).upper()


def _first_name(name: str) -> str:
    return name.strip().split()[0] if name.strip() else "Seller"


def _delivery_areas(currency: str) -> list[BuyerDeliveryArea]:
    return [
        BuyerDeliveryArea(
            id=a["id"],
            label=a["label"],
            fee=_money(int(a["feeMinor"]), currency),
        )
        for a in DEFAULT_DELIVERY_AREAS
    ]


def _find_area(areas: list[BuyerDeliveryArea], area_id: str) -> BuyerDeliveryArea | None:
    return next((a for a in areas if a.id == area_id), None)


def _clamp_qty(qty: int, stock: int) -> int:
    if stock <= 0:
        return 0
    return min(max(1, int(qty)), stock)


def _is_purchasable(product: BuyerProduct) -> bool:
    # assumed default — confirm before public launch (§10: description-only
    # listings block checkout until a real photo exists).
    return product.status == "live" and product.stock > 0 and product.hasOriginalPhoto


def _order_net(order: OrderRow) -> int:
    return order.item_minor - order.fee_minor - order.disbursement_minor


class BuyerService:
    def __init__(
        self,
        session: AsyncSession,
        redis: Redis,
        payments: PaymentProvider | None = None,
        *,
        fee_rate: float = 0.03,
        disbursement_minor: int = 100,
    ) -> None:
        self._session = session
        self._redis = redis
        self._payments = payments or FakePaymentProvider()
        self._fee_rate = fee_rate
        self._disbursement = disbursement_minor

    async def _resolve_shop(self, slug: str) -> ShopRow | None:
        # assumed default — confirm before public launch (§10: old slugs
        # redirect forever, never expire). slug_history rows are never
        # pruned, so a renamed shop's old link keeps resolving indefinitely.
        cleaned = slug.strip().lower()
        if not cleaned:
            return None
        hist = (
            await self._session.execute(
                select(SlugHistoryRow).where(SlugHistoryRow.slug == cleaned)
            )
        ).scalar_one_or_none()
        shop_id: str | None = None
        if hist is not None:
            shop_id = hist.shop_id
        else:
            shop = (
                await self._session.execute(select(ShopRow).where(ShopRow.slug == cleaned))
            ).scalar_one_or_none()
            return shop
        return await self._session.get(ShopRow, shop_id) if shop_id else None

    def _to_buyer_shop(self, shop: ShopRow) -> BuyerShop:
        areas = _delivery_areas(shop.currency)
        paid_fees = [a.fee.amountMinor for a in areas if a.fee.amountMinor > 0]
        delivery_from = min(paid_fees) if paid_fees else 0
        since = shop.created_at
        if since.tzinfo is None:
            since = since.replace(tzinfo=timezone.utc)
        months = max(1, int((datetime.now(timezone.utc) - since).days / 30) or 1)
        return BuyerShop(
            id=shop.id,
            name=shop.name,
            slug=shop.slug,
            city=shop.city,
            currency=shop.currency,  # type: ignore[arg-type]
            tagline=f"Selling from {shop.city}",
            whatsappPrefillName=_first_name(shop.name),
            seller=BuyerSellerRecord(
                initials=_initials(shop.name),
                sellingSinceLabel=f"{months} mo",
                deliveredLabel="—",
                confirmedPctLabel="—",
                shipsLabel="Same day",
                repliesLabel="Usually fast",
                isNewerSeller=months < 3,
                verifiedWallet=True,
            ),
            recentDeliveries=[],
            deliveryAreas=areas,
            deliveryFrom=_money(delivery_from, shop.currency),
        )

    def _draft_to_product(self, row: ProductRow, shop: ShopRow) -> BuyerProduct:
        draft = draft_from_payload(row.payload)
        title = draft.title.get("en") or next(iter(draft.title.values()), "Listing")
        desc = draft.description.get("en") or next(iter(draft.description.values()), "")
        eyebrow = str(draft.category)
        variants = list(draft.variants) if draft.variants else ["Standard"]
        status = row.status
        if status == "draft":
            status = "removed"
        if draft.stock <= 0 and status == "live":
            status = "oos"
        images: list[BuyerProductImage] = [
            BuyerProductImage(kind="own", label="taken by the seller", palette=0, beads=12)
        ]
        for i, _gen in enumerate(draft.images.generated[:3]):
            images.append(
                BuyerProductImage(
                    kind="ai",
                    label=f"styled · look {i + 1}",
                    palette=i + 1,
                    beads=10 + i,
                )
            )
        short = "".join(w[0] for w in title.split()[:2]).upper() or "IT"
        return BuyerProduct(
            id=row.id,
            shopId=shop.id,
            title=title,
            eyebrow=str(eyebrow or "Listing"),
            description=desc,
            price=_money(draft.price.amountMinor, draft.price.currency),
            stock=draft.stock,
            status=status,  # type: ignore[arg-type]
            variants=variants,
            images=images,
            shortLabel=short[:4],
            # A description-only draft's `original` is never null — it keeps
            # the skeleton's `data:image/svg` placeholder instead (see
            # GenerationOrchestrator._assemble_draft) — so a real photo is
            # detected by URL shape, the same check that decides whether to
            # overwrite it in the first place.
            hasOriginalPhoto=not draft.images.original.url.startswith("data:image/svg"),
        )

    def _catalogue(self, products: list[BuyerProduct]) -> list[BuyerCatalogueItem]:
        return [
            BuyerCatalogueItem(
                id=p.id,
                title=p.title,
                price=p.price,
                status=p.status,
                palette=p.images[0].palette if p.images else 0,
            )
            for p in products
            if p.status != "removed"
        ]

    async def _products_for_shop(self, shop: ShopRow) -> list[BuyerProduct]:
        rows = (
            (await self._session.execute(select(ProductRow).where(ProductRow.shop_id == shop.id)))
            .scalars()
            .all()
        )
        return [self._draft_to_product(r, shop) for r in rows]

    async def get_shop_by_slug(self, slug: str) -> BuyerShopPage | None:
        shop = await self._resolve_shop(slug)
        if shop is None:
            return None
        products = await self._products_for_shop(shop)
        catalogue = self._catalogue(products)
        live = sum(1 for p in products if p.status == "live")
        return BuyerShopPage(
            shop=self._to_buyer_shop(shop),
            catalogue=catalogue,
            liveCount=live,
        )

    async def get_product(self, slug: str, product_id: str) -> BuyerProductPage | None:
        shop = await self._resolve_shop(slug)
        if shop is None:
            return None
        products = await self._products_for_shop(shop)
        product = next((p for p in products if p.id == product_id), None)
        if product is None or product.status == "removed":
            return None
        return BuyerProductPage(
            shop=self._to_buyer_shop(shop),
            product=product,
            catalogue=self._catalogue(products),
        )

    async def get_product_or_gone(self, slug: str, product_id: str) -> dict[str, Any] | None:
        shop = await self._resolve_shop(slug)
        if shop is None:
            return None
        products = await self._products_for_shop(shop)
        catalogue = self._catalogue(products)
        buyer_shop = self._to_buyer_shop(shop)
        product = next((p for p in products if p.id == product_id), None)
        if product is None or product.status == "removed":
            return {"kind": "gone", "shop": buyer_shop, "catalogue": catalogue}
        return {
            "kind": "product",
            "page": BuyerProductPage(shop=buyer_shop, product=product, catalogue=catalogue),
        }

    async def _reserved_qty(self, product_id: str, except_session: str | None = None) -> int:
        total = 0
        async for key in self._redis.scan_iter(match="buyer:reserve:*"):
            raw = await self._redis.get(key)
            if not raw:
                continue
            data = json.loads(raw)
            if data.get("productId") != product_id:
                continue
            if except_session and data.get("sessionId") == except_session:
                continue
            total += int(data.get("qty", 0))
        return total

    async def _available_stock(
        self, product: BuyerProduct, except_session: str | None = None
    ) -> int:
        reserved = await self._reserved_qty(product.id, except_session)
        return max(0, product.stock - reserved)

    async def _save_session(self, session: BuyerCheckoutSession) -> None:
        ttl_s = max(
            1, int((session.expiresAt - int(datetime.now(timezone.utc).timestamp() * 1000)) / 1000)
        )
        await self._redis.set(
            CHECKOUT_KEY.format(id=session.id),
            session.model_dump_json(),
            ex=ttl_s,
        )

    async def _read_session(self, session_id: str) -> BuyerCheckoutSession | None:
        raw = await self._redis.get(CHECKOUT_KEY.format(id=session_id))
        if not raw:
            return None
        session = BuyerCheckoutSession.model_validate_json(raw)
        now = int(datetime.now(timezone.utc).timestamp() * 1000)
        if session.expiresAt <= now:
            await self._redis.delete(CHECKOUT_KEY.format(id=session_id))
            await self._release_reservation(session_id)
            return None
        return session

    async def _release_reservation(self, session_id: str) -> None:
        await self._redis.delete(RESERVE_KEY.format(id=session_id))
        momo_raw = await self._redis.get(MOMO_KEY.format(id=session_id))
        if momo_raw:
            meta = json.loads(momo_raw)
            ref = meta.get("providerRef")
            if ref:
                await self._payments.cancel_collection(ref)
                await self._redis.delete(MOMO_BY_REF_KEY.format(ref=ref))
            await self._redis.delete(MOMO_KEY.format(id=session_id))

    async def _acquire_reserve_lock(self, product_id: str) -> str | None:
        """Best-effort short-lived distributed lock serializing reservation
        checks for one product. Without this, `_reserved_qty` (a scan-and-sum
        over individual session keys) plus a later `SET` is a classic
        check-then-act race: two concurrent callers can both read "0 reserved
        so far" before either has written its own key, and both reserve the
        same last unit. Fails closed (returns None) if the lock can't be
        acquired in time, rather than risk an unguarded reservation."""
        token = new_id()
        lock_key = RESERVE_LOCK_KEY.format(product_id=product_id)
        waited = 0.0
        while waited < RESERVE_LOCK_MAX_WAIT_SECONDS:
            if await self._redis.set(lock_key, token, nx=True, ex=RESERVE_LOCK_TTL_SECONDS):
                return token
            await asyncio.sleep(RESERVE_LOCK_RETRY_SECONDS)
            waited += RESERVE_LOCK_RETRY_SECONDS
        return None

    async def _release_reserve_lock(self, product_id: str, token: str) -> None:
        lock_key = RESERVE_LOCK_KEY.format(product_id=product_id)
        # Only release if we still hold it — the TTL is the backstop if a
        # process dies mid-critical-section, so don't clear someone else's
        # lock acquired after ours expired.
        if await self._redis.get(lock_key) == token:
            await self._redis.delete(lock_key)

    async def _fresh_stock(self, product_id: str) -> tuple[int, str] | None:
        """Re-reads stock/status straight from the DB, bypassing this
        session's identity map. `product.stock` on the `BuyerProduct` passed
        into `_soft_reserve` is a snapshot taken once at the very start of
        the request — by the time a concurrent winner has committed its
        decrement and released its reservation, that snapshot is stale, and
        no amount of locking around the *reservation* check alone fixes that
        (the lock only serializes readers of the same stale number). This
        must be called while holding the reservation lock so the read is
        ordered against the winner's commit-then-release sequence."""
        row = await self._session.get(ProductRow, product_id, populate_existing=True)
        if row is None:
            return None
        draft = draft_from_payload(row.payload)
        return draft.stock, row.status

    async def _soft_reserve(self, session: BuyerCheckoutSession, product: BuyerProduct) -> bool:
        if not _is_purchasable(product):
            return False
        token = await self._acquire_reserve_lock(product.id)
        if token is None:
            return False
        try:
            fresh = await self._fresh_stock(product.id)
            if fresh is None:
                return False
            stock, status = fresh
            if status != "live" or stock <= 0:
                return False
            reserved = await self._reserved_qty(product.id, session.id)
            available = max(0, stock - reserved)
            if session.qty > available:
                return False
            await self._redis.set(
                RESERVE_KEY.format(id=session.id),
                json.dumps(
                    {
                        "sessionId": session.id,
                        "productId": product.id,
                        "qty": session.qty,
                    }
                ),
                ex=MOMO_TIMEOUT_SECONDS + 5,
            )
            return True
        finally:
            await self._release_reserve_lock(product.id, token)

    async def create_checkout_session(
        self, input_data: CreateCheckoutSessionInput
    ) -> CreateCheckoutSessionResult:
        shop = await self._resolve_shop(input_data.slug)
        if shop is None:
            return CreateCheckoutFail(reason="not_found")
        products = await self._products_for_shop(shop)
        product = next((p for p in products if p.id == input_data.productId), None)
        if product is None:
            return CreateCheckoutFail(reason="not_found")
        if product.status == "removed":
            return CreateCheckoutFail(reason="removed")
        if not _is_purchasable(product):
            return CreateCheckoutFail(reason="oos")

        areas = _delivery_areas(shop.currency)
        area = _find_area(areas, input_data.areaId)
        if area is None:
            return CreateCheckoutFail(reason="invalid")

        variant = (
            input_data.variant
            if input_data.variant in product.variants
            else (product.variants[0] if product.variants else "")
        )
        if not variant:
            return CreateCheckoutFail(reason="invalid")

        available = await self._available_stock(product)
        qty = _clamp_qty(input_data.qty, available)
        if qty < 1:
            return CreateCheckoutFail(reason="oos")

        now = int(datetime.now(timezone.utc).timestamp() * 1000)
        session_id = secrets.token_urlsafe(8)[:10]
        session = BuyerCheckoutSession(
            id=session_id,
            slug=shop.slug,
            productId=product.id,
            variant=variant,
            qty=qty,
            areaId=area.id,
            ship=area.fee,
            itemUnit=product.price,
            createdAt=now,
            expiresAt=now + CHECKOUT_SESSION_TTL_MS,
        )
        await self._save_session(session)
        return CreateCheckoutOk(
            sessionId=session_id,
            checkoutPath=f"/{shop.slug}/checkout?c={session_id}",
        )

    async def get_checkout_session(self, session_id: str) -> BuyerCheckoutSession | None:
        return await self._read_session(session_id)

    async def get_checkout_page(self, slug: str, session_id: str) -> BuyerCheckoutPage | None:
        shop = await self._resolve_shop(slug)
        if shop is None:
            return None
        session = await self._read_session(session_id)
        if session is None:
            return None
        session_shop = await self._resolve_shop(session.slug)
        if session_shop is None or session_shop.id != shop.id:
            return None
        products = await self._products_for_shop(shop)
        product = next((p for p in products if p.id == session.productId), None)
        if product is None or product.status == "removed":
            return None
        return BuyerCheckoutPage(
            shop=self._to_buyer_shop(shop),
            product=product,
            session=session,
        )

    async def notify_restock(self, input_data: NotifyRestockInput) -> dict[str, Any]:
        shop = await self._resolve_shop(input_data.slug)
        if shop is None:
            return {"ok": False, "reason": "not_found"}
        product = await self._session.get(ProductRow, input_data.productId)
        if product is None or product.shop_id != shop.id:
            return {"ok": False, "reason": "not_found"}
        digits = _digits(input_data.phoneDigits)
        if len(digits) < 8:
            return {"ok": False, "reason": "invalid_phone"}
        self._session.add(
            RestockNotifyRow(
                id=new_id(),
                shop_id=shop.id,
                product_id=product.id,
                phone_digits=digits,
            )
        )
        await self._session.flush()
        return {"ok": True}

    async def report_listing(self, input_data: ReportListingInput) -> dict[str, Any]:
        shop = await self._resolve_shop(input_data.slug)
        shop_id = shop.id if shop else "unknown"
        product_id = input_data.productId
        self._session.add(
            ListingReportRow(
                id=new_id(),
                shop_id=shop_id,
                product_id=product_id,
                reason=input_data.reason,
            )
        )
        await self._session.flush()
        return {"ok": True}

    def _validate_buyer_fields(self, input_data: PlaceBuyerOrderInput) -> bool:
        if not input_data.buyerName.strip():
            return False
        if len(_digits(input_data.buyerPhone)) < 9:
            return False
        if input_data.paymentMethod in {"mtn", "airtel"}:
            if len(_digits(input_data.payPhone)) < 9:
                return False
        if input_data.deliveryMode == "deliver" and not input_data.areaId:
            return False
        return True

    async def _resolve_place(
        self, input_data: PlaceBuyerOrderInput
    ) -> tuple[BuyerCheckoutSession, BuyerProduct, ShopRow] | None:
        session = await self._read_session(input_data.sessionId)
        if session is None:
            return None
        shop = await self._resolve_shop(session.slug)
        if shop is None:
            return None
        products = await self._products_for_shop(shop)
        product = next((p for p in products if p.id == session.productId), None)
        if product is None:
            return None
        return session, product, shop

    async def _check_momo_rate(self, session_id: str) -> bool:
        key = MOMO_RL_KEY.format(id=session_id)
        count = await self._redis.incr(key)
        if count == 1:
            await self._redis.expire(key, 15 * 60)
        return count <= 8

    async def start_momo_payment(self, input_data: PlaceBuyerOrderInput) -> StartMomoPaymentResult:
        if not await self._check_momo_rate(input_data.sessionId):
            return StartMomoFail(reason="rate_limited")
        if not self._validate_buyer_fields(input_data):
            return StartMomoFail(reason="invalid")
        if input_data.paymentMethod == "cod":
            return StartMomoFail(reason="invalid")

        resolved = await self._resolve_place(input_data)
        if resolved is None:
            return StartMomoFail(reason="session_expired")
        session, product, shop = resolved
        if not _is_purchasable(product):
            return StartMomoFail(reason="oos")
        if not await self._soft_reserve(session, product):
            return StartMomoFail(reason="oos")

        prompt_phone = _digits(input_data.payPhone) or _digits(input_data.buyerPhone)
        ship = 0 if input_data.deliveryMode == "pickup" else session.ship.amountMinor
        amount = product.price.amountMinor * session.qty + ship
        rail = "airtel" if input_data.paymentMethod == "airtel" else "mtn"
        result = await self._payments.initiate_collection(
            session_id=session.id,
            amount_minor=amount,
            currency=shop.currency,
            phone=prompt_phone,
            rail=rail,
        )
        meta = {
            "providerRef": result.providerRef,
            "sessionId": session.id,
            "input": input_data.model_dump(mode="json"),
            "amountMinor": amount,
            "currency": shop.currency,
            "startedAt": datetime.now(timezone.utc).timestamp(),
        }
        await self._redis.set(
            MOMO_KEY.format(id=session.id),
            json.dumps(meta),
            ex=MOMO_TIMEOUT_SECONDS + 5,
        )
        await self._redis.set(
            MOMO_BY_REF_KEY.format(ref=result.providerRef),
            session.id,
            ex=MOMO_TIMEOUT_SECONDS + 5,
        )
        return StartMomoOk(promptPhone=result.promptPhone or prompt_phone)

    async def cancel_momo_payment(self, session_id: str) -> dict[str, Any]:
        await self._release_reservation(session_id)
        return {"ok": True}

    async def _commit_stock(self, product_id: str, qty: int) -> ProductRow | None:
        row = await self._session.get(ProductRow, product_id)
        if row is None:
            return None
        draft = draft_from_payload(row.payload)
        next_stock = max(0, draft.stock - qty)
        draft.stock = next_stock
        row.payload = draft_to_payload(draft, existing=row.payload)
        if next_stock == 0:
            row.status = "oos"
        return row

    async def _create_held_order(
        self,
        *,
        shop: ShopRow,
        product: BuyerProduct,
        session: BuyerCheckoutSession,
        input_data: PlaceBuyerOrderInput,
    ) -> OrderRow | None:
        areas = _delivery_areas(shop.currency)
        if input_data.deliveryMode == "pickup":
            area_id = "pickup"
            area_label = "Pickup"
            ship_minor = 0
        else:
            area = _find_area(areas, input_data.areaId) or _find_area(areas, session.areaId)
            if area is None:
                return None
            area_id = area.id
            area_label = area.label
            ship_minor = area.fee.amountMinor

        item_minor = product.price.amountMinor * session.qty
        fee = int(round(item_minor * self._fee_rate))
        phone = _digits(input_data.buyerPhone)
        pay_phone = _digits(input_data.payPhone) or phone
        code = f"{secrets.randbelow(10000):04d}"
        order_id = str(1000 + secrets.randbelow(9000))
        while await self._session.get(OrderRow, order_id) is not None:
            order_id = str(1000 + secrets.randbelow(9000))

        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
        events = [
            {
                "id": "e1",
                "title": (
                    "Order held by SolAI"
                    if input_data.paymentMethod != "cod"
                    else "Cash on delivery — held until you confirm"
                ),
                "subtitle": f"{PAYMENT_LABELS.get(input_data.paymentMethod, 'Paid')} · {area_label}",
                "whenLabel": _time_label(),
                "tone": "hold",
            },
            {
                "id": "e2",
                "title": "Waiting for courier",
                "subtitle": "Seller prepares your order",
                "whenLabel": "Soon",
                "tone": "wait",
            },
        ]
        payload = {
            "slug": shop.slug,
            "productTitle": product.title,
            "shortLabel": product.shortLabel,
            "variant": session.variant,
            "deliveryMode": input_data.deliveryMode,
            "areaId": area_id,
            "areaLabel": area_label,
            "landmark": input_data.landmark,
            "paymentMethod": input_data.paymentMethod,
            "payPhone": pay_phone,
            "paymentLabel": PAYMENT_LABELS.get(input_data.paymentMethod, input_data.paymentMethod),
            "sellerName": shop.name,
            "sellerFirstName": _first_name(shop.name),
            "palette": product.images[0].palette if product.images else 0,
            "beads": product.images[0].beads if product.images else 12,
            "events": events,
            "buyerStatus": "held",
            "createdAtMs": now_ms,
        }

        order = OrderRow(
            id=order_id,
            shop_id=shop.id,
            product_id=product.id,
            internal_status="held",
            seller_status="held",
            buyer_name=input_data.buyerName.strip(),
            buyer_area=area_label,
            buyer_phone_e164=phone,
            qty=session.qty,
            currency=shop.currency,
            item_minor=item_minor,
            delivery_minor=ship_minor,
            fee_minor=fee,
            disbursement_minor=self._disbursement,
            delivery_code=code,
            courier_label="Moto · pending",
            buyer_payload=payload,
        )
        self._session.add(order)
        await append_ledger(
            self._session,
            shop_id=shop.id,
            entry_type="sale_held",
            amount_minor=item_minor + ship_minor,
            currency=shop.currency,
            order_id=order.id,
            idempotency_key=f"held:{order.id}",
        )
        await append_ledger(
            self._session,
            shop_id=shop.id,
            entry_type="fee",
            amount_minor=-fee,
            currency=shop.currency,
            order_id=order.id,
            idempotency_key=f"fee:{order.id}",
        )
        self._session.add(
            OrderEventRow(
                id=new_id(),
                order_id=order.id,
                shop_id=shop.id,
                event_type="created",
                actor="buyer",
                payload={"paymentMethod": input_data.paymentMethod},
            )
        )
        await self._session.flush()
        return order

    async def confirm_payment(self, input_data: PlaceBuyerOrderInput) -> PlaceBuyerOrderResult:
        if not self._validate_buyer_fields(input_data):
            return PlaceOrderFail(reason="invalid")
        if input_data.paymentMethod == "cod":
            return PlaceOrderFail(reason="invalid")

        resolved = await self._resolve_place(input_data)
        if resolved is None:
            return PlaceOrderFail(reason="session_expired")
        session, product, shop = resolved

        reserved = await self._redis.exists(RESERVE_KEY.format(id=session.id))
        if not reserved:
            if not await self._soft_reserve(session, product):
                return PlaceOrderFail(reason="oos")

        momo_raw = await self._redis.get(MOMO_KEY.format(id=session.id))
        if momo_raw:
            meta = json.loads(momo_raw)
            ref = meta.get("providerRef")
            if ref:
                status = await self._payments.get_collection_status(ref)
                if status.status == "pending":
                    # Fake path: treat confirm as buyer approved the prompt.
                    status = await self._payments.confirm_collection(ref)
                if status.status != "succeeded":
                    return PlaceOrderFail(reason="invalid")

        if not _is_purchasable(product) and not reserved:
            return PlaceOrderFail(reason="oos")

        order = await self._create_held_order(
            shop=shop, product=product, session=session, input_data=input_data
        )
        if order is None:
            return PlaceOrderFail(reason="invalid")

        await self._commit_stock(product.id, session.qty)
        # Commit before releasing the reservation: get_db_session only
        # commits at request teardown, so a concurrent request's read of
        # this product's stock wouldn't see the decrement yet. Releasing the
        # reservation first would leave a window with neither guard active.
        await self._session.commit()
        await self._release_reservation(session.id)
        await self._redis.delete(CHECKOUT_KEY.format(id=session.id))
        return PlaceOrderOk(orderId=order.id, orderPath=f"/order/{order.id}")

    async def place_cod_order(self, input_data: PlaceBuyerOrderInput) -> PlaceBuyerOrderResult:
        if not self._validate_buyer_fields(input_data):
            return PlaceOrderFail(reason="invalid")
        if input_data.paymentMethod != "cod":
            return PlaceOrderFail(reason="invalid")

        resolved = await self._resolve_place(input_data)
        if resolved is None:
            return PlaceOrderFail(reason="session_expired")
        session, product, shop = resolved
        if not _is_purchasable(product):
            return PlaceOrderFail(reason="oos")

        # Unlike confirm_payment (MoMo), this path had no reservation step at
        # all — two concurrent COD requests on the last unit could both pass
        # a plain `qty > available_stock` check and both create a held order,
        # overselling by one. Soft-reserve first, same as the MoMo path.
        reserved = await self._redis.exists(RESERVE_KEY.format(id=session.id))
        if not reserved:
            if not await self._soft_reserve(session, product):
                return PlaceOrderFail(reason="oos")

        order = await self._create_held_order(
            shop=shop, product=product, session=session, input_data=input_data
        )
        if order is None:
            await self._release_reservation(session.id)
            return PlaceOrderFail(reason="invalid")

        await self._commit_stock(product.id, session.qty)
        # Same ordering fix as confirm_payment — commit before releasing the
        # reservation, or a concurrent request racing this one can see stale
        # (pre-decrement) stock in the same gap.
        await self._session.commit()
        await self._release_reservation(session.id)
        await self._redis.delete(CHECKOUT_KEY.format(id=session.id))
        return PlaceOrderOk(orderId=order.id, orderPath=f"/order/{order.id}")

    def _row_to_buyer_order(self, row: OrderRow) -> BuyerOrder:
        payload = row.buyer_payload or {}
        if row.internal_status == "refunded" or payload.get("buyerStatus") == "refunded":
            status = "refunded"
        elif payload.get("buyerStatus") in {"disputed", "done"}:
            status = payload["buyerStatus"]
        elif row.seller_status == "paid" or row.internal_status == "released":
            status = "done"
        elif row.seller_status == "transit" or row.internal_status == "in_transit":
            status = "transit"
        elif row.seller_status == "problem" or payload.get("buyerStatus") == "disputed":
            status = "disputed"
        else:
            status = payload.get("buyerStatus") or "held"

        phone = row.buyer_phone_e164 or ""
        events_raw = payload.get("events") or []
        events = [BuyerOrderEvent.model_validate(e) for e in events_raw]
        created_ms = int(payload.get("createdAtMs") or row.created_at.timestamp() * 1000)
        courier = None
        if payload.get("courier"):
            courier = payload["courier"]
        dispute = None
        if payload.get("dispute"):
            dispute = payload["dispute"]
        refund = None
        if payload.get("refund"):
            refund = payload["refund"]
        return BuyerOrder(
            id=row.id,
            slug=str(payload.get("slug", "")),
            productId=row.product_id,
            productTitle=str(payload.get("productTitle", "Item")),
            shortLabel=str(payload.get("shortLabel", "IT")),
            variant=str(payload.get("variant", "")),
            qty=row.qty,
            item=_money(row.item_minor, row.currency),
            delivery=_money(row.delivery_minor, row.currency),
            total=_money(row.item_minor + row.delivery_minor, row.currency),
            status=status,  # type: ignore[arg-type]
            deliveryCode=row.delivery_code,
            buyerName=row.buyer_name,
            buyerPhone=phone,
            buyerPhoneMasked=_mask_phone(phone),
            deliveryMode=payload.get("deliveryMode", "deliver"),  # type: ignore[arg-type]
            areaId=str(payload.get("areaId", "")),
            areaLabel=str(payload.get("areaLabel", row.buyer_area)),
            landmark=str(payload.get("landmark", "")),
            paymentMethod=payload.get("paymentMethod", "cod"),  # type: ignore[arg-type]
            payPhone=str(payload.get("payPhone", "")),
            paymentLabel=str(payload.get("paymentLabel", "")),
            sellerName=str(payload.get("sellerName", "")),
            sellerFirstName=str(payload.get("sellerFirstName", "")),
            palette=int(payload.get("palette", 0)),
            beads=int(payload.get("beads", 12)),
            createdAt=created_ms,
            events=events,
            deliveryWindowTitle=str(
                payload.get("deliveryWindowTitle") or "Today, between 2pm and 6pm"
            ),
            deliveryWindowNote=str(
                payload.get("deliveryWindowNote")
                or f"{payload.get('sellerFirstName') or 'Seller'} usually ships the same day."
            ),
            courier=courier,
            dispute=dispute,
            refund=refund,
            rating=payload.get("rating"),
            codeAcceptedLabel=payload.get("codeAcceptedLabel"),
            sellerSuspended=payload.get("sellerSuspended"),
        )

    async def get_order(self, order_id: str) -> BuyerOrder | None:
        row = await self._session.get(OrderRow, order_id)
        if row is None:
            return None
        return self._row_to_buyer_order(row)

    async def confirm_received(self, input_data: ConfirmReceivedInput) -> dict[str, Any]:
        row = await self._session.get(OrderRow, input_data.orderId)
        if row is None:
            return {"ok": False, "reason": "not_found"}
        if row.seller_status not in {"held", "transit"}:
            return {"ok": False, "reason": "bad_status"}
        last4 = _digits(input_data.phoneLast4)
        if len(last4) != 4:
            return {"ok": False, "reason": "invalid"}
        phone = row.buyer_phone_e164 or ""
        if not phone.endswith(last4):
            return {"ok": False, "reason": "wrong_phone"}

        settled = 4
        net = _order_net(row)
        row.internal_status = "released"
        row.seller_status = "paid"
        row.settled_seconds = settled
        row.released_at = datetime.now(timezone.utc)

        payload = dict(row.buyer_payload or {})
        payload["buyerStatus"] = "done"
        payload["codeAcceptedLabel"] = _time_label()
        events = list(payload.get("events") or [])
        events = [e for e in events if e.get("tone") != "wait"]
        events.append(
            {
                "id": "e-done",
                "title": "You confirmed receipt",
                "subtitle": f"Code path · {_first_name(str(payload.get('sellerName', 'Seller')))} paid",
                "whenLabel": _time_label(),
                "tone": "ok",
            }
        )
        payload["events"] = events
        row.buyer_payload = payload

        try:
            _, created = await append_ledger(
                self._session,
                shop_id=row.shop_id,
                entry_type="sale_released",
                amount_minor=net,
                currency=row.currency,
                order_id=row.id,
                idempotency_key=f"release:{row.id}",
                reference="buyer_confirm",
            )
            if not created:
                # append_ledger's own idempotency check found the winner's
                # entry already committed (no IntegrityError to catch) — a
                # concurrent seller-side release or another confirm-received
                # retry already released this order's money.
                await self._session.rollback()
                return {"ok": True}
            self._session.add(
                PayoutRow(
                    id=f"PO-{new_id()[:8].upper()}",
                    shop_id=row.shop_id,
                    order_id=row.id,
                    amount_minor=net,
                    currency=row.currency,
                    settled_seconds=settled,
                )
            )
            self._session.add(
                OrderEventRow(
                    id=new_id(),
                    order_id=row.id,
                    shop_id=row.shop_id,
                    event_type="released",
                    actor="buyer",
                    payload={"method": "confirm_received"},
                )
            )
            await self._session.flush()
        except IntegrityError:
            # The rarer true race: both readers passed append_ledger's
            # existing-check before either committed, and this one lost the
            # simultaneous INSERT on the unique idempotency_key.
            await self._session.rollback()
        return {"ok": True}

    async def report_problem(self, input_data: ReportBuyerProblemInput) -> dict[str, Any]:
        row = await self._session.get(OrderRow, input_data.orderId)
        if row is None:
            return {"ok": False, "reason": "not_found"}
        if row.seller_status not in {"held", "transit"}:
            return {"ok": False, "reason": "bad_status"}
        case_id = f"D-{2000 + secrets.randbelow(8000)}"
        row.internal_status = "disputed"
        row.seller_status = "problem"
        row.problem_reason = PROBLEM_COPY.get(input_data.reason, input_data.reason)
        payload = dict(row.buyer_payload or {})
        payload["buyerStatus"] = "disputed"
        payload["dispute"] = {
            "caseId": case_id,
            "reason": PROBLEM_COPY.get(input_data.reason, input_data.reason),
            "slaDeadlineAt": int(
                (datetime.now(timezone.utc) + timedelta(hours=48)).timestamp() * 1000
            ),
        }
        events = list(payload.get("events") or [])
        events.append(
            {
                "id": "e-dispute",
                "title": "Problem reported",
                "subtitle": "Money stays held until a person reads this",
                "whenLabel": "Just now",
                "tone": "bad",
            }
        )
        payload["events"] = events
        row.buyer_payload = payload
        self._session.add(
            OrderEventRow(
                id=new_id(),
                order_id=row.id,
                shop_id=row.shop_id,
                event_type="problem_reported",
                actor="buyer",
                payload={"reason": input_data.reason, "caseId": case_id},
            )
        )
        await self._session.flush()
        return {"ok": True, "caseId": case_id}

    async def cancel_held_order(self, order_id: str) -> dict[str, Any]:
        row = await self._session.get(OrderRow, order_id)
        if row is None:
            return {"ok": False, "reason": "not_found"}
        if row.seller_status != "held":
            return {"ok": False, "reason": "bad_status"}

        row.internal_status = "refunded"
        row.seller_status = "problem"  # surface in seller problem lane
        payload = dict(row.buyer_payload or {})
        payload["buyerStatus"] = "refunded"
        payload["refund"] = {
            "toLabel": payload.get("paymentLabel", "Wallet"),
            "sentLabel": "Just now",
            "arrivesLabel": "Under a minute",
        }
        events = list(payload.get("events") or [])
        events.append(
            {
                "id": "e-cancel",
                "title": "Order cancelled",
                "subtitle": "Held amount returned",
                "whenLabel": "Just now",
                "tone": "bad",
            }
        )
        payload["events"] = events
        row.buyer_payload = payload

        # Restore stock
        product = await self._session.get(ProductRow, row.product_id)
        if product is not None:
            draft = draft_from_payload(product.payload)
            draft.stock = draft.stock + row.qty
            product.payload = draft_to_payload(draft, existing=product.payload)
            if product.status == "oos" and draft.stock > 0:
                product.status = "live"

        await append_ledger(
            self._session,
            shop_id=row.shop_id,
            entry_type="refund",
            amount_minor=-(row.item_minor + row.delivery_minor),
            currency=row.currency,
            order_id=row.id,
            idempotency_key=f"refund:{row.id}",
        )
        # Reverse fee
        await append_ledger(
            self._session,
            shop_id=row.shop_id,
            entry_type="adjustment",
            amount_minor=row.fee_minor,
            currency=row.currency,
            order_id=row.id,
            idempotency_key=f"fee_reverse:{row.id}",
        )
        self._session.add(
            OrderEventRow(
                id=new_id(),
                order_id=row.id,
                shop_id=row.shop_id,
                event_type="cancelled",
                actor="buyer",
                payload={},
            )
        )
        await self._session.flush()
        return {"ok": True}

    async def rate_order(self, order_id: str, rating: str) -> dict[str, Any]:
        row = await self._session.get(OrderRow, order_id)
        if row is None:
            return {"ok": False, "reason": "not_found"}
        payload = dict(row.buyer_payload or {})
        status = payload.get("buyerStatus")
        if row.seller_status != "paid" and status != "done":
            return {"ok": False, "reason": "bad_status"}
        payload["rating"] = rating
        row.buyer_payload = payload
        await self._session.flush()
        return {"ok": True}

    async def add_dispute_detail(self, order_id: str, detail: str) -> dict[str, Any]:
        row = await self._session.get(OrderRow, order_id)
        if row is None:
            return {"ok": False, "reason": "not_found"}
        payload = dict(row.buyer_payload or {})
        if payload.get("buyerStatus") != "disputed" and row.seller_status != "problem":
            return {"ok": False, "reason": "bad_status"}
        dispute = dict(payload.get("dispute") or {})
        dispute["detail"] = detail.strip()
        payload["dispute"] = dispute
        row.buyer_payload = payload
        await self._session.flush()
        return {"ok": True}

    async def mark_courier_collected(self, order_id: str) -> dict[str, Any]:
        row = await self._session.get(OrderRow, order_id)
        if row is None:
            return {"ok": False, "reason": "not_found"}
        if row.seller_status != "held":
            return {"ok": False, "reason": "bad_status"}
        row.internal_status = "in_transit"
        row.seller_status = "transit"
        row.courier_label = "Moto · on the way"
        payload = dict(row.buyer_payload or {})
        payload["buyerStatus"] = "transit"
        payload["courier"] = {
            "name": "Eric N.",
            "initials": "EN",
            "vehicleLabel": "Moto",
            "collectedLabel": "Just now",
            "etaLabel": "25–40 min",
            "trackPct": 35,
        }
        events = list(payload.get("events") or [])
        events = [e for e in events if e.get("id") != "e2"]
        events.append(
            {
                "id": "e-transit",
                "title": "Courier collected",
                "subtitle": "On the way to you",
                "whenLabel": "Just now",
                "tone": "ok",
            }
        )
        payload["events"] = events
        row.buyer_payload = payload
        self._session.add(
            OrderEventRow(
                id=new_id(),
                order_id=row.id,
                shop_id=row.shop_id,
                event_type="courier_collected",
                actor="system",
                payload={},
            )
        )
        await self._session.flush()
        return {"ok": True}

    async def handle_collection_webhook(self, provider_ref: str, kind: str) -> dict[str, Any]:
        """Update MoMo collection; auto-place order on success when input cached."""
        session_id = await self._redis.get(MOMO_BY_REF_KEY.format(ref=provider_ref))
        if not session_id:
            return {"ok": True, "handled": False}
        if kind == "collection.succeeded":
            momo_raw = await self._redis.get(MOMO_KEY.format(id=session_id))
            if not momo_raw:
                return {"ok": True, "handled": False}
            meta = json.loads(momo_raw)
            input_data = PlaceBuyerOrderInput.model_validate(meta["input"])
            result = await self.confirm_payment(input_data)
            return {"ok": True, "handled": True, "result": result.model_dump(mode="json")}
        if kind in {"collection.failed", "collection.cancelled"}:
            await self._release_reservation(session_id)
            return {"ok": True, "handled": True}
        return {"ok": True, "handled": False}
