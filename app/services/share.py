"""Share service — captions from generation cache, checklist per shop."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError, ValidationAppError
from app.models.draft import DraftRow
from app.models.publish import ProductRow, ShareChecklistRow
from app.models.shop import ShopRow
from app.schemas.draft import draft_from_payload
from app.schemas.publish import shop_url_for_slug
from app.schemas.share import (
    CHECKLIST_IDS,
    ChecklistId,
    ChecklistState,
    ShareData,
    ShareProductSummary,
    ShareSummary,
)
from app.services.publish import PublishService


def _fallback_captions(shop_name: str, title: str, shop_url: str) -> dict[str, dict[str, str]]:
    return {
        "en": {
            "friendly": f"Just listed at {shop_name}: {title}. {shop_url}",
            "short": f"{title} — {shop_url}",
            "offer": f"Fair price on {title}. Tap to buy: {shop_url}",
        },
        "rw": {
            "friendly": f"Nabishyizemo kuri {shop_name}: {title}. {shop_url}",
            "short": f"{title} — {shop_url}",
            "offer": f"Igiciro gikwiye kuri {title}. Kanda ugure: {shop_url}",
        },
    }


class ShareService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_share_data(self, draft_id: str) -> ShareData:
        product = (
            await self._session.execute(
                select(ProductRow).where(ProductRow.draft_id == draft_id)
            )
        ).scalar_one_or_none()
        if product is None:
            # Wait briefly if publish is still running (deep-link race).
            publish = PublishService(self._session)
            status = await publish.get_publish_status(draft_id)
            if status.phase == "running":
                raise ValidationAppError(
                    "This shop is not published yet.",
                    code="not_published",
                )
            if status.phase != "done":
                raise ValidationAppError(
                    "This shop is not published yet.",
                    code="not_published",
                )
            product = (
                await self._session.execute(
                    select(ProductRow).where(ProductRow.draft_id == draft_id)
                )
            ).scalar_one_or_none()
            if product is None:
                raise ValidationAppError(
                    "This shop is not published yet.",
                    code="not_published",
                )

        shop = await self._session.get(ShopRow, product.shop_id)
        if shop is None:
            raise NotFoundError("Shop not found")

        draft_row = await self._session.get(DraftRow, draft_id)
        payload = product.payload
        draft = draft_from_payload(payload)
        title = draft.title.get("en") or next(iter(draft.title.values()), "Listing")
        shop_url = shop_url_for_slug(shop.slug)
        captions = None
        if draft_row and isinstance(draft_row.payload, dict):
            captions = draft_row.payload.get("_shareCaptions")
        if not captions and isinstance(payload, dict):
            captions = payload.get("_shareCaptions")
        if not isinstance(captions, dict):
            captions = _fallback_captions(shop.name, title, shop_url)

        checklist_row = await self._session.get(ShareChecklistRow, shop.id)
        checklist = (
            ChecklistState(
                family=checklist_row.family,
                customer=checklist_row.customer,
                group=checklist_row.group,
                reposter=checklist_row.reposter,
                status=checklist_row.status,
            )
            if checklist_row
            else ChecklistState()
        )

        return ShareData(
            summary=ShareSummary(
                shopName=shop.name,
                shopSlug=shop.slug,
                shopUrl=shop_url,
                shopHost="solai.shop/",
                city="Kigali",
                product=ShareProductSummary(
                    title=title,
                    priceMinor=draft.price.amountMinor,
                    currency=draft.price.currency,
                ),
                captions=captions,
            ),
            checklist=checklist,
        )

    async def set_checklist_item(
        self, draft_id: str, item_id: ChecklistId, checked: bool
    ) -> ChecklistState:
        if item_id not in CHECKLIST_IDS:
            raise ValidationAppError("Unknown checklist item", code="invalid_checklist")

        product = (
            await self._session.execute(
                select(ProductRow).where(ProductRow.draft_id == draft_id)
            )
        ).scalar_one_or_none()
        if product is None:
            raise ValidationAppError(
                "This shop is not published yet.",
                code="not_published",
            )

        row = await self._session.get(ShareChecklistRow, product.shop_id)
        if row is None:
            row = ShareChecklistRow(shop_id=product.shop_id)
            self._session.add(row)
            await self._session.flush()

        setattr(row, item_id, checked)
        await self._session.flush()
        return ChecklistState(
            family=row.family,
            customer=row.customer,
            group=row.group,
            reposter=row.reposter,
            status=row.status,
        )
