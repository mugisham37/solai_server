"""Dashboard service — shop-scoped reads/writes + release/problem/ledger."""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import new_id
from app.models.order import (
    BoostCampaignRow,
    NotificationRow,
    OrderEventRow,
    OrderRow,
    PayoutRow,
    ProductViewRow,
)
from app.models.publish import ProductRow, SlugHistoryRow
from app.models.shop import ShopRow
from app.schemas.dashboard import (
    DEFAULT_ORDER_PAGE_SIZE,
    HOME_SPARKLINE,
    HOME_SPARKLINE_HIGHLIGHT,
    DashboardNotification,
    DashboardOrder,
    DashboardPayout,
    DashboardProduct,
    DashboardShop,
    HomeSnapshot,
    Money,
    MoneySnapshot,
    OrderListQuery,
    OrderListResult,
    ReleaseOrderFail,
    ReleaseOrderOk,
    ReleaseOrderResult,
    SaveProductInput,
    SaveShopSettingsInput,
)
from app.schemas.draft import draft_from_payload, draft_to_payload
from app.services.ledger import append_ledger, sum_ledger
from app.services.publish import set_current_slug
from app.services.slug import sanitise_slug
from app.services.slug_rules import is_reserved_slug

# Matches frontend RATE_LIMITS.deliveryCodePerOrder in src/lib/rate-limit.ts
DELIVERY_CODE_LIMIT = 10
DELIVERY_CODE_WINDOW_SECONDS = 15 * 60


def _money(amount: int, currency: str) -> Money:
    return Money(amountMinor=amount, currency=currency)  # type: ignore[arg-type]


def _rail_label(rail: str) -> str:
    return {
        "mtn-momo": "MTN Mobile Money",
        "airtel-money": "Airtel Money",
        "mpesa": "M-Pesa",
        "bank": "Bank transfer",
    }.get(rail, rail)


def _relative_when(dt: datetime) -> str:
    now = datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    delta = now - dt
    secs = int(delta.total_seconds())
    if secs < 60:
        return "Just now"
    if secs < 3600:
        m = secs // 60
        return f"{m} min ago"
    if secs < 86400:
        h = secs // 3600
        return f"{h} hour{'s' if h != 1 else ''} ago"
    days = secs // 86400
    if days == 1:
        return "Yesterday"
    return f"{days} days ago"


def resolve_product_status(stock: int, on_sale: bool) -> str:
    if not on_sale:
        return "draft"
    if stock <= 0:
        return "oos"
    return "live"


def order_net_minor(order: OrderRow) -> int:
    return order.item_minor - order.fee_minor - order.disbursement_minor


def order_total_minor(order: OrderRow) -> int:
    return order.item_minor + order.delivery_minor


class DashboardService:
    def __init__(self, session: AsyncSession, shop_id: str, redis: Redis) -> None:
        self._session = session
        self._shop_id = shop_id
        self._redis = redis

    async def _check_delivery_code_rate(self, order_id: str, ip: str | None) -> bool:
        key = f"rl:delivery-code:{order_id}:{ip or 'unknown'}"
        count = await self._redis.incr(key)
        if count == 1:
            await self._redis.expire(key, DELIVERY_CODE_WINDOW_SECONDS)
        return count <= DELIVERY_CODE_LIMIT

    async def _shop(self) -> ShopRow:
        shop = await self._session.get(ShopRow, self._shop_id)
        if shop is None:
            raise LookupError("shop")
        return shop

    async def available_balance(self, currency: str) -> Money:
        # Wallet = released nets credited to seller.
        released = await sum_ledger(
            self._session, self._shop_id, entry_types=["sale_released", "adjustment"]
        )
        withdrawals = await sum_ledger(
            self._session, self._shop_id, entry_types=["payout"]
        )
        # payout entries are negative; sum already signed
        return _money(released + withdrawals, currency)

    async def held_balance(self, currency: str) -> Money:
        rows = (
            await self._session.execute(
                select(OrderRow).where(
                    OrderRow.shop_id == self._shop_id,
                    # "problem" covers two different situations sharing one
                    # status value: a genuine open dispute (internal_status
                    # "disputed"/"problem_reported" — money is still sitting
                    # there, unresolved) and a cancelled/refunded order
                    # (internal_status "refunded" — money actually left).
                    # Excluding refunded orders here is what keeps "money
                    # stays held until a person reads this" true on the
                    # dashboard too, not just in the buyer-facing copy —
                    # without it, opening a dispute made the held balance
                    # silently drop to zero as if the money had vanished.
                    OrderRow.seller_status.in_(["held", "transit", "problem"]),
                    OrderRow.internal_status != "refunded",
                )
            )
        ).scalars().all()
        total = sum(order_total_minor(o) for o in rows)
        return _money(total, currency)

    async def to_dashboard_shop(self) -> DashboardShop:
        shop = await self._shop()
        dest = shop.payout_destination or {}
        available = await self.available_balance(shop.currency)
        return DashboardShop(
            id=shop.id,
            draftId=shop.draft_id or "",
            name=shop.name,
            slug=shop.slug,
            city=shop.city,
            currency=shop.currency,  # type: ignore[arg-type]
            plan=shop.plan,  # type: ignore[arg-type]
            lang=shop.lang,
            walletLabel=_rail_label(str(dest.get("rail", "mtn-momo"))),
            walletMasked=str(dest.get("maskedIdentifier", "")),
            holderName=str(dest.get("verifiedHolderName", "")),
            deliveryEnabled=shop.delivery_enabled,
            pickupEnabled=shop.pickup_enabled,
            notifySms=shop.notify_sms,
            notifyWa=shop.notify_wa,
            availableBalance=available,
        )

    def _product_row_to_dashboard(self, row: ProductRow, views: int, sold: int) -> DashboardProduct:
        draft = draft_from_payload(row.payload)
        title = draft.title.get("en") or next(iter(draft.title.values()), "Listing")
        desc = draft.description.get("en") or next(iter(draft.description.values()), "")
        return DashboardProduct(
            id=row.id,
            name=title,
            price=_money(draft.price.amountMinor, draft.price.currency),
            stock=draft.stock,
            status=row.status,  # type: ignore[arg-type]
            views=views,
            sold=sold,
            palette=0,
            description=desc,
        )

    async def _views_for(self, product_id: str) -> int:
        return int(
            (
                await self._session.execute(
                    select(func.count())
                    .select_from(ProductViewRow)
                    .where(
                        ProductViewRow.shop_id == self._shop_id,
                        ProductViewRow.product_id == product_id,
                    )
                )
            ).scalar_one()
        )

    async def _sold_for(self, product_id: str) -> int:
        return int(
            (
                await self._session.execute(
                    select(func.coalesce(func.sum(OrderRow.qty), 0)).where(
                        OrderRow.shop_id == self._shop_id,
                        OrderRow.product_id == product_id,
                        OrderRow.seller_status.in_(["paid", "held", "transit"]),
                    )
                )
            ).scalar_one()
        )

    def _order_to_dashboard(self, row: OrderRow) -> DashboardOrder:
        return DashboardOrder(
            id=row.id,
            buyerName=row.buyer_name,
            buyerArea=row.buyer_area,
            productId=row.product_id,
            qty=row.qty,
            item=_money(row.item_minor, row.currency),
            delivery=_money(row.delivery_minor, row.currency),
            fee=_money(row.fee_minor, row.currency),
            disbursement=_money(row.disbursement_minor, row.currency),
            status=row.seller_status,  # type: ignore[arg-type]
            whenLabel=_relative_when(row.created_at),
            courierLabel=row.courier_label,
            deliveryCode=row.delivery_code,
            settledSeconds=row.settled_seconds,
            problemReason=row.problem_reason,
        )

    async def get_shop(self) -> DashboardShop:
        return await self.to_dashboard_shop()

    async def get_products(self) -> list[DashboardProduct]:
        rows = (
            await self._session.execute(
                select(ProductRow).where(ProductRow.shop_id == self._shop_id)
            )
        ).scalars().all()
        out: list[DashboardProduct] = []
        for row in rows:
            out.append(
                self._product_row_to_dashboard(
                    row,
                    await self._views_for(row.id),
                    await self._sold_for(row.id),
                )
            )
        return out

    async def get_product(self, product_id: str) -> DashboardProduct | None:
        row = await self._session.get(ProductRow, product_id)
        if row is None or row.shop_id != self._shop_id:
            return None
        return self._product_row_to_dashboard(
            row, await self._views_for(row.id), await self._sold_for(row.id)
        )

    async def get_orders(self, query: OrderListQuery) -> OrderListResult:
        rows = (
            await self._session.execute(
                select(OrderRow)
                .where(OrderRow.shop_id == self._shop_id)
                .order_by(OrderRow.created_at.desc())
            )
        ).scalars().all()
        products = {p.id: p for p in await self.get_products()}
        filtered: list[OrderRow] = []
        q = (query.q or "").strip().lower()
        for order in rows:
            if query.filter != "all" and order.seller_status != query.filter:
                continue
            if q:
                pname = products.get(order.product_id)
                hay = " ".join(
                    [
                        order.id,
                        order.buyer_name,
                        order.buyer_area,
                        pname.name if pname else "",
                    ]
                ).lower()
                if q not in hay:
                    continue
            filtered.append(order)

        counts = {
            "all": len(rows),
            "held": sum(1 for o in rows if o.seller_status == "held"),
            "transit": sum(1 for o in rows if o.seller_status == "transit"),
            "paid": sum(1 for o in rows if o.seller_status == "paid"),
            "problem": sum(1 for o in rows if o.seller_status == "problem"),
        }
        page = max(1, query.page)
        page_size = query.pageSize or DEFAULT_ORDER_PAGE_SIZE
        start = (page - 1) * page_size
        page_rows = filtered[start : start + page_size]
        return OrderListResult(
            rows=[self._order_to_dashboard(o) for o in page_rows],
            total=len(filtered),
            page=page,
            pageSize=page_size,
            counts=counts,
        )

    async def get_order(self, order_id: str) -> DashboardOrder | None:
        row = await self._session.get(OrderRow, order_id)
        if row is None or row.shop_id != self._shop_id:
            return None
        return self._order_to_dashboard(row)

    async def get_payouts(self) -> list[DashboardPayout]:
        rows = (
            await self._session.execute(
                select(PayoutRow)
                .where(PayoutRow.shop_id == self._shop_id)
                .order_by(PayoutRow.created_at.desc())
            )
        ).scalars().all()
        return [
            DashboardPayout(
                id=r.id,
                whenLabel=_relative_when(r.created_at),
                amount=_money(r.amount_minor, r.currency),
                orderId=r.order_id,
                settledSeconds=r.settled_seconds,
            )
            for r in rows
        ]

    async def get_notifications(self) -> list[DashboardNotification]:
        rows = (
            await self._session.execute(
                select(NotificationRow)
                .where(NotificationRow.shop_id == self._shop_id)
                .order_by(NotificationRow.created_at.desc())
            )
        ).scalars().all()
        return [
            DashboardNotification(
                id=r.id,
                title=r.title,
                subtitle=r.subtitle,
                subject=r.subject,
                kind=r.kind,  # type: ignore[arg-type]
                read=r.read,
            )
            for r in rows
        ]

    async def get_needs_you_count(self) -> int:
        rows = (
            await self._session.execute(
                select(func.count())
                .select_from(OrderRow)
                .where(
                    OrderRow.shop_id == self._shop_id,
                    OrderRow.seller_status.in_(["held", "problem"]),
                )
            )
        ).scalar_one()
        return int(rows)

    async def get_home_snapshot(self) -> HomeSnapshot:
        shop = await self.to_dashboard_shop()
        orders = (
            await self._session.execute(
                select(OrderRow)
                .where(OrderRow.shop_id == self._shop_id)
                .order_by(OrderRow.created_at.desc())
            )
        ).scalars().all()
        held = next((o for o in orders if o.seller_status == "held"), None)
        delivered = sum(1 for o in orders if o.seller_status == "paid")
        problems = sum(1 for o in orders if o.seller_status == "problem")
        week_ago = datetime.now(timezone.utc) - timedelta(days=7)
        views_week = int(
            (
                await self._session.execute(
                    select(func.count())
                    .select_from(ProductViewRow)
                    .where(
                        ProductViewRow.shop_id == self._shop_id,
                        ProductViewRow.viewed_at >= week_ago,
                    )
                )
            ).scalar_one()
        )
        held_bal = await self.held_balance(shop.currency)
        return HomeSnapshot(
            shop=shop,
            availableBalance=shop.availableBalance,
            heldBalance=held_bal,
            needsYouOrder=self._order_to_dashboard(held) if held else None,
            recentOrders=[self._order_to_dashboard(o) for o in orders[:4]],
            kpis={
                "viewsWeek": views_week,
                "viewsDeltaPct": 0,
                "ordersTotal": len(orders),
                "ordersDelta": 0,
                "delivered": delivered,
                "problems": problems,
            },
            sellerScore={
                "deliveredConfirmed": delivered,
                "deliveredTarget": max(delivered, 1),
                "holdProgressPct": 60,
                "ordersUntilShorterHold": max(0, 10 - delivered),
            },
            sparkline=list(HOME_SPARKLINE),
            sparklineHighlightIndex=HOME_SPARKLINE_HIGHLIGHT,
        )

    async def get_money_snapshot(self) -> MoneySnapshot:
        shop = await self.to_dashboard_shop()
        orders = (
            await self._session.execute(
                select(OrderRow).where(OrderRow.shop_id == self._shop_id)
            )
        ).scalars().all()
        payouts = await self.get_payouts()
        lifetime = sum(p.amount.amountMinor for p in payouts)
        month = sum(o.item_minor for o in orders)
        return MoneySnapshot(
            shop=shop,
            availableBalance=shop.availableBalance,
            heldBalance=await self.held_balance(shop.currency),
            lifetimePaid=_money(lifetime, shop.currency),
            monthSales=_money(month, shop.currency),
            payouts=payouts,
            plan=shop.plan,  # type: ignore[arg-type]
        )

    async def search(self, query: str) -> dict[str, list]:
        q = query.strip().lower()
        if not q:
            return {"orders": [], "products": []}
        orders = await self.get_orders(OrderListQuery(q=q, pageSize=50))
        products = [p for p in await self.get_products() if q in p.name.lower()]
        return {"orders": orders.rows, "products": products}

    async def release_order(
        self, order_id: str, code: str, *, ip: str | None = None
    ) -> ReleaseOrderResult:
        if not await self._check_delivery_code_rate(order_id, ip):
            return ReleaseOrderFail(
                error="rate_limited", retryAfterMs=DELIVERY_CODE_WINDOW_SECONDS * 1000
            )
        row = await self._session.get(OrderRow, order_id)
        if row is None or row.shop_id != self._shop_id:
            return ReleaseOrderFail(error="not_found")
        if row.seller_status not in {"held", "transit"}:
            # Idempotent: already released → return current as success-shaped fail
            if row.seller_status == "paid":
                payouts = await self.get_payouts()
                payout = next((p for p in payouts if p.orderId == order_id), None)
                if payout:
                    return ReleaseOrderOk(order=self._order_to_dashboard(row), payout=payout)
            return ReleaseOrderFail(error="not_releasable")
        if code.strip() != row.delivery_code:
            return ReleaseOrderFail(error="wrong_code")

        settled = 4
        net = order_net_minor(row)
        row.internal_status = "released"
        row.seller_status = "paid"
        row.settled_seconds = settled
        row.released_at = datetime.now(timezone.utc)

        payout = PayoutRow(
            id=f"PO-{new_id()[:8].upper()}",
            shop_id=self._shop_id,
            order_id=row.id,
            amount_minor=net,
            currency=row.currency,
            settled_seconds=settled,
        )

        async def _already_released() -> ReleaseOrderResult:
            # A concurrent release (or confirm_received) already recorded the
            # ledger entry/payout for this order — return that as success
            # rather than duplicating it or surfacing a 500 to this caller.
            fresh = await self._session.get(OrderRow, order_id)
            assert fresh is not None
            payouts = await self.get_payouts()
            existing_payout = next((p for p in payouts if p.orderId == order_id), None)
            if existing_payout is None:
                return ReleaseOrderFail(error="not_releasable")
            return ReleaseOrderOk(order=self._order_to_dashboard(fresh), payout=existing_payout)

        try:
            _, created = await append_ledger(
                self._session,
                shop_id=self._shop_id,
                entry_type="sale_released",
                amount_minor=net,
                currency=row.currency,
                order_id=row.id,
                idempotency_key=f"release:{row.id}",
                reference="seller_delivery_code",
            )
            if not created:
                # append_ledger's own idempotency check found the winner's
                # entry already committed — no IntegrityError to catch here,
                # so this must be handled explicitly rather than falling
                # through to unconditionally add a second payout below.
                await self._session.rollback()
                return await _already_released()
            self._session.add(payout)
            self._session.add(
                OrderEventRow(
                    id=new_id(),
                    order_id=row.id,
                    shop_id=self._shop_id,
                    event_type="released",
                    actor="seller",
                    payload={"method": "delivery_code", "ip": ip},
                )
            )
            await self._session.flush()
        except IntegrityError:
            # The rarer true race: both readers passed append_ledger's
            # existing-check before either committed, and this one lost the
            # simultaneous INSERT on the unique idempotency_key.
            await self._session.rollback()
            return await _already_released()
        return ReleaseOrderOk(
            order=self._order_to_dashboard(row),
            payout=DashboardPayout(
                id=payout.id,
                whenLabel="Just now",
                amount=_money(net, row.currency),
                orderId=row.id,
                settledSeconds=settled,
            ),
        )

    async def report_order_problem(self, order_id: str, reason: str) -> dict:
        row = await self._session.get(OrderRow, order_id)
        if row is None or row.shop_id != self._shop_id:
            return {"ok": False, "error": "not_found"}
        row.internal_status = "problem_reported"
        row.seller_status = "problem"
        row.problem_reason = reason
        self._session.add(
            OrderEventRow(
                id=new_id(),
                order_id=row.id,
                shop_id=self._shop_id,
                event_type="problem_reported",
                actor="seller",
                payload={"reason": reason},
            )
        )
        await self._session.flush()
        return {"ok": True}

    async def save_product(self, input_data: SaveProductInput) -> dict:
        row = await self._session.get(ProductRow, input_data.id)
        if row is None or row.shop_id != self._shop_id:
            return {"ok": False, "error": "not_found"}
        name = input_data.name.strip()
        if not name or input_data.priceMinor <= 0 or input_data.stock < 0:
            return {"ok": False, "error": "validation"}
        draft = draft_from_payload(row.payload)
        status = resolve_product_status(input_data.stock, input_data.onSale)
        updated = draft.model_copy(
            update={
                "title": {**draft.title, "en": name},
                "description": {**draft.description, "en": input_data.description},
                "stock": input_data.stock,
                "price": draft.price.model_copy(update={"amountMinor": input_data.priceMinor}),
            }
        )
        row.payload = draft_to_payload(updated, existing=row.payload)
        row.status = status
        await self._session.flush()
        product = self._product_row_to_dashboard(
            row, await self._views_for(row.id), await self._sold_for(row.id)
        )
        return {"ok": True, "product": product.model_dump(mode="json")}

    async def delete_product(self, product_id: str) -> dict:
        row = await self._session.get(ProductRow, product_id)
        if row is None or row.shop_id != self._shop_id:
            return {"ok": False, "error": "not_found"}
        await self._session.delete(row)
        await self._session.flush()
        return {"ok": True}

    async def save_shop_settings(self, input_data: SaveShopSettingsInput) -> dict:
        shop = await self._shop()
        shop.name = input_data.name.strip() or shop.name
        clean = sanitise_slug(input_data.slug) or shop.slug
        if clean != shop.slug and not is_reserved_slug(clean):
            # Settings slug change does not consume free publish change — update shop + history.
            owner = (
                await self._session.execute(
                    select(SlugHistoryRow).where(SlugHistoryRow.slug == clean)
                )
            ).scalar_one_or_none()
            if owner is None or owner.shop_id == shop.id:
                await set_current_slug(self._session, shop, clean)
        shop.city = input_data.city.strip() or shop.city
        shop.lang = input_data.lang
        shop.delivery_enabled = input_data.deliveryEnabled
        shop.pickup_enabled = input_data.pickupEnabled
        shop.notify_sms = input_data.notifySms
        shop.notify_wa = input_data.notifyWa
        await self._session.flush()
        dash = await self.to_dashboard_shop()
        return {"ok": True, "shop": dash.model_dump(mode="json")}

    async def switch_plan(self, plan: str) -> dict:
        shop = await self._shop()
        shop.plan = plan
        await self._session.flush()
        dash = await self.to_dashboard_shop()
        return {"ok": True, "shop": dash.model_dump(mode="json")}

    async def start_boost(self, product_id: str, budget_minor: int) -> dict:
        row = await self._session.get(ProductRow, product_id)
        if row is None or row.shop_id != self._shop_id:
            return {"ok": False, "error": "not_found"}
        if budget_minor <= 0:
            return {"ok": False, "error": "validation"}
        # Record-only — no ad network (prompt §13).
        reach = max(10, budget_minor // 50)
        self._session.add(
            BoostCampaignRow(
                id=new_id(),
                shop_id=self._shop_id,
                product_id=product_id,
                budget_minor=budget_minor,
                estimated_reach=reach,
                status="recorded",
            )
        )
        await self._session.flush()
        return {"ok": True}


async def create_held_order(
    session: AsyncSession,
    *,
    shop_id: str,
    product_id: str,
    buyer_name: str,
    buyer_area: str,
    item_minor: int,
    currency: str = "RWF",
    qty: int = 1,
    delivery_minor: int = 1200,
    fee_rate: float = 0.03,
) -> OrderRow:
    """Helper for tests / M6 COD path — creates held order + sale_held ledger."""
    fee = int(round(item_minor * fee_rate))
    code = f"{secrets.randbelow(10000):04d}"
    order = OrderRow(
        id=str(1000 + secrets.randbelow(9000)),
        shop_id=shop_id,
        product_id=product_id,
        internal_status="held",
        seller_status="held",
        buyer_name=buyer_name,
        buyer_area=buyer_area,
        qty=qty,
        currency=currency,
        item_minor=item_minor,
        delivery_minor=delivery_minor,
        fee_minor=fee,
        disbursement_minor=100,
        delivery_code=code,
        courier_label="Moto · pending",
    )
    session.add(order)
    await append_ledger(
        session,
        shop_id=shop_id,
        entry_type="sale_held",
        amount_minor=item_minor + delivery_minor,
        currency=currency,
        order_id=order.id,
        idempotency_key=f"held:{order.id}",
    )
    await append_ledger(
        session,
        shop_id=shop_id,
        entry_type="fee",
        amount_minor=-fee,
        currency=currency,
        order_id=order.id,
        idempotency_key=f"fee:{order.id}",
    )
    await session.flush()
    return order
