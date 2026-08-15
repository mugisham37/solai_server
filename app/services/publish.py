"""Publish job orchestration — poll-based, transactional commit at the end."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.providers.embeddings import GeminiEmbedder
from app.core.db import get_session_factory
from app.core.errors import NotFoundError, ValidationAppError
from app.core.security import new_id
from app.core.settings import get_settings
from app.core.tasks import spawn_background_task
from app.models.draft import DraftRow
from app.models.publish import ProductRow, PublishJobRow, SlugHistoryRow
from app.models.shop import ShopRow
from app.schemas.draft import Draft, draft_from_payload, draft_to_payload
from app.schemas.publish import (
    PUBLISH_STAGES,
    SLUG_FREE_CHANGES,
    LivePayoutSummary,
    LiveProductSummary,
    LiveSummary,
    PublishDone,
    PublishFailed,
    PublishRunning,
    PublishStage,
    PublishStatus,
    SlugAvailable,
    SlugChangeFail,
    SlugChangeOk,
    SlugChangeResult,
    SlugCheckResult,
    SlugUnavailable,
    shop_url_for_slug,
)
from app.services.slug import (
    derive_slug_suggestions,
    sanitise_slug,
    slug_too_short,
)
from app.services.slug_rules import is_reserved_slug


def _rail_label(rail: str) -> str:
    return {
        "mtn-momo": "MTN Mobile Money",
        "airtel-money": "Airtel Money",
        "mpesa": "M-Pesa",
        "bank": "Bank transfer",
    }.get(rail, rail)


async def set_current_slug(session: AsyncSession, shop: ShopRow, slug: str) -> None:
    """Point `shop` at `slug` and keep slug_history consistent.

    `slug_history.slug` is unique, so renaming back to one of the shop's own
    retired slugs must reuse that row rather than insert a second one.
    """
    rows = (
        await session.execute(
            select(SlugHistoryRow).where(SlugHistoryRow.shop_id == shop.id)
        )
    ).scalars().all()
    reused = None
    for row in rows:
        if row.slug == slug:
            reused = row
        elif row.is_current:
            row.is_current = False

    shop.slug = slug
    if reused is not None:
        reused.is_current = True
        return
    session.add(SlugHistoryRow(id=new_id(), shop_id=shop.id, slug=slug, is_current=True))


def _initial_stages(slug: str) -> list[dict[str, Any]]:
    stages = []
    for i, stage in enumerate(PUBLISH_STAGES):
        label = (
            f"Reserving solai.shop/{slug}"
            if stage["id"] == "reserve"
            else stage["label"]
        )
        status = "pending"
        stages.append({"id": stage["id"], "label": label, "status": status})
    return stages


class PublishService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def start_publish(
        self,
        draft_id: str,
        dispatch: Callable[[str], Awaitable[None]] | None = None,
    ) -> PublishStatus:
        """dispatch decides HOW the job runs (inline asyncio task vs. Arq
        enqueue) — the route supplies it so this service stays agnostic of
        execution strategy. Defaults to the inline behavior for callers
        (e.g. app/services/share.py's publish-on-demand fallback) that don't
        need Arq-aware dispatch."""
        existing_product = (
            await self._session.execute(
                select(ProductRow).where(ProductRow.draft_id == draft_id)
            )
        ).scalar_one_or_none()
        if existing_product is not None:
            return await self._status_from_product(existing_product)

        job = (
            await self._session.execute(
                select(PublishJobRow).where(PublishJobRow.draft_id == draft_id)
            )
        ).scalar_one_or_none()
        if job is not None:
            return self._status_from_job(job)

        draft_row = await self._session.get(DraftRow, draft_id)
        if draft_row is None:
            return PublishFailed(message="Draft not found.")
        if not draft_row.shop_id:
            return PublishFailed(message="Create your payout account before publishing.")

        shop = await self._session.get(ShopRow, draft_row.shop_id)
        if shop is None:
            return PublishFailed(message="Shop not found.")

        job = PublishJobRow(
            id=new_id(),
            draft_id=draft_id,
            shop_id=shop.id,
            status="queued",
            progress=0,
            stages=_initial_stages(shop.slug),
            slug=shop.slug,
        )
        self._session.add(job)
        await self._session.flush()
        job_id = job.id
        await self._session.commit()

        if dispatch is not None:
            await dispatch(job_id)
        else:
            spawn_background_task(run_publish_job(job_id), name=f"publish:{job_id}")
        # Re-read for immediate status
        refreshed = await self._session.get(PublishJobRow, job_id)
        assert refreshed is not None
        return self._status_from_job(refreshed)

    async def get_publish_status(self, draft_id: str) -> PublishStatus:
        product = (
            await self._session.execute(
                select(ProductRow).where(ProductRow.draft_id == draft_id)
            )
        ).scalar_one_or_none()
        if product is not None:
            return await self._status_from_product(product)

        job = (
            await self._session.execute(
                select(PublishJobRow).where(PublishJobRow.draft_id == draft_id)
            )
        ).scalar_one_or_none()
        if job is None:
            return PublishFailed(message="Publishing has not started.")
        return self._status_from_job(job)

    async def check_slug(self, draft_id: str, slug: str) -> SlugCheckResult:
        draft_row = await self._session.get(DraftRow, draft_id)
        current = ""
        if draft_row and draft_row.shop_id:
            shop = await self._session.get(ShopRow, draft_row.shop_id)
            current = shop.slug if shop else ""

        clean = sanitise_slug(slug)
        if not clean or slug_too_short(clean):
            return SlugUnavailable(reason="invalid", suggestions=[])

        if is_reserved_slug(clean):
            return SlugUnavailable(
                reason="reserved",
                suggestions=derive_slug_suggestions(clean, "kigali", [clean]),
            )

        owner = await self._slug_owner_shop_id(clean)
        if owner and (not draft_row or owner != draft_row.shop_id):
            return SlugUnavailable(
                reason="taken",
                suggestions=derive_slug_suggestions(clean, "kigali", [clean]),
            )
        if clean == current:
            return SlugAvailable()
        return SlugAvailable()

    async def change_slug(self, draft_id: str, next_slug: str) -> SlugChangeResult:
        product = (
            await self._session.execute(
                select(ProductRow).where(ProductRow.draft_id == draft_id)
            )
        ).scalar_one_or_none()
        if product is None:
            return SlugChangeFail(
                reason="invalid", message="This shop is not published yet."
            )

        shop = await self._session.get(ShopRow, product.shop_id)
        if shop is None:
            return SlugChangeFail(reason="invalid", message="Shop not found.")

        changes_used = await self._slug_change_count(shop.id)
        if changes_used >= SLUG_FREE_CHANGES:
            return SlugChangeFail(
                reason="no-changes-left",
                message="You have already changed your link.",
            )

        clean = sanitise_slug(next_slug)
        if not clean or slug_too_short(clean):
            return SlugChangeFail(reason="invalid", message="That link is too short.")
        if is_reserved_slug(clean):
            return SlugChangeFail(reason="reserved", message="That link is not available.")
        owner = await self._slug_owner_shop_id(clean)
        if owner and owner != shop.id:
            return SlugChangeFail(reason="taken", message="Someone already has that one.")
        if clean == shop.slug:
            return SlugChangeOk(slug=clean, shopUrl=shop_url_for_slug(clean))

        await set_current_slug(self._session, shop, clean)
        await self._session.flush()
        return SlugChangeOk(slug=clean, shopUrl=shop_url_for_slug(clean))

    async def resolve_slug(self, slug: str) -> str | None:
        """Return the shop's current canonical slug for any historical slug."""
        clean = sanitise_slug(slug)
        row = (
            await self._session.execute(
                select(SlugHistoryRow).where(SlugHistoryRow.slug == clean)
            )
        ).scalar_one_or_none()
        if row is None:
            # Also allow current shop.slug before history row exists
            shop = (
                await self._session.execute(select(ShopRow).where(ShopRow.slug == clean))
            ).scalar_one_or_none()
            return shop.slug if shop else None
        current = (
            await self._session.execute(
                select(SlugHistoryRow).where(
                    SlugHistoryRow.shop_id == row.shop_id,
                    SlugHistoryRow.is_current.is_(True),
                )
            )
        ).scalar_one_or_none()
        if current:
            return current.slug
        shop = await self._session.get(ShopRow, row.shop_id)
        return shop.slug if shop else None

    async def _slug_owner_shop_id(self, slug: str) -> str | None:
        hist = (
            await self._session.execute(
                select(SlugHistoryRow).where(SlugHistoryRow.slug == slug)
            )
        ).scalar_one_or_none()
        if hist:
            return hist.shop_id
        shop = (
            await self._session.execute(select(ShopRow).where(ShopRow.slug == slug))
        ).scalar_one_or_none()
        return shop.id if shop else None

    async def _slug_change_count(self, shop_id: str) -> int:
        rows = (
            await self._session.execute(
                select(SlugHistoryRow).where(SlugHistoryRow.shop_id == shop_id)
            )
        ).scalars().all()
        # First slug is free reservation; additional rows beyond 1 are changes.
        return max(0, len(rows) - 1)

    def _status_from_job(self, job: PublishJobRow) -> PublishStatus:
        if job.status == "failed":
            return PublishFailed(message=job.error_message or "Publishing failed.")
        if job.status == "done" and job.summary:
            return PublishDone(summary=LiveSummary.model_validate(job.summary))
        stages = [PublishStage.model_validate(s) for s in (job.stages or [])]
        return PublishRunning(stages=stages, progress=job.progress)

    async def _status_from_product(self, product: ProductRow) -> PublishStatus:
        shop = await self._session.get(ShopRow, product.shop_id)
        if shop is None:
            return PublishFailed(message="Shop missing for published product.")
        draft = draft_from_payload(product.payload)
        changes_used = await self._slug_change_count(shop.id)
        summary = build_live_summary(shop, draft, slug_changes_remaining=SLUG_FREE_CHANGES - changes_used)
        return PublishDone(summary=summary)


def build_live_summary(
    shop: ShopRow,
    draft: Draft,
    *,
    slug_changes_remaining: int,
) -> LiveSummary:
    title = draft.title.get("en") or next(iter(draft.title.values()), "Listing")
    image_count = (
        1
        + len(draft.images.additionalOriginals)
        + len(draft.images.generated)
    )
    dest = shop.payout_destination or {}
    return LiveSummary(
        shopName=shop.name,
        shopSlug=shop.slug,
        shopUrl=shop_url_for_slug(shop.slug),
        product=LiveProductSummary(
            title=title,
            priceMinor=draft.price.amountMinor,
            currency=draft.price.currency,
            stock=draft.stock,
            imageCount=max(image_count, 1),
            madeToOrder=draft.madeToOrder,
        ),
        payout=LivePayoutSummary(
            railLabel=_rail_label(str(dest.get("rail", "mtn-momo"))),
            maskedIdentifier=str(dest.get("maskedIdentifier", "")),
            holderName=str(dest.get("verifiedHolderName", "")),
        ),
        slugChangesRemaining=max(0, slug_changes_remaining),
    )


async def run_publish_job(job_id: str) -> None:
    """Background publish runner (inline). Commits product only after all stages."""
    factory = get_session_factory()
    try:
        async with factory() as session:
            job = await session.get(PublishJobRow, job_id)
            if job is None or job.status in {"done", "failed"}:
                return
            job.status = "running"
            await session.commit()

            stages = list(job.stages or _initial_stages(job.slug))
            total = len(PUBLISH_STAGES)
            for i, stage_def in enumerate(PUBLISH_STAGES):
                job = await session.get(PublishJobRow, job_id)
                if job is None:
                    return
                for j, s in enumerate(stages):
                    if j < i:
                        s["status"] = "done"
                    elif j == i:
                        s["status"] = "active"
                        if s["id"] == "reserve":
                            s["label"] = f"Reserving solai.shop/{job.slug}"
                    else:
                        s["status"] = "pending"
                job.stages = stages
                job.progress = int(((i + 0.5) / total) * 100)
                await session.commit()
                await asyncio.sleep(stage_def["ms"] / 1000)

            # Transactional commit of visible state
            job = await session.get(PublishJobRow, job_id)
            assert job is not None
            draft_row = await session.get(DraftRow, job.draft_id)
            shop = await session.get(ShopRow, job.shop_id)
            if draft_row is None or shop is None:
                job.status = "failed"
                job.error_message = "Draft or shop missing at commit."
                await session.commit()
                return

            draft = draft_from_payload(draft_row.payload)
            embed_text = " ".join(
                filter(
                    None,
                    [draft.title.get("en"), draft.description.get("en"), draft.category],
                )
            )
            embedding = await GeminiEmbedder(get_settings()).embed(embed_text)
            product = ProductRow(
                id=new_id(),
                shop_id=shop.id,
                draft_id=draft.id,
                status="live" if draft.stock > 0 else "oos",
                payload=draft_to_payload(draft, existing=draft_row.payload),
                category=draft.category,
                condition=draft.condition,
                embedding=embedding,
                momo_enabled=True,
                buyer_protection_enabled=True,
            )
            session.add(product)

            # Ensure this shop has its reservation row. Scoped to the shop: a
            # row for the same slug under a *different* shop must not suppress
            # it, or the shop starts with no reservation and silently gets an
            # extra free slug change.
            await set_current_slug(session, shop, shop.slug)

            for s in stages:
                s["status"] = "done"
            summary = build_live_summary(shop, draft, slug_changes_remaining=SLUG_FREE_CHANGES)
            job.stages = stages
            job.progress = 100
            job.status = "done"
            job.summary = summary.model_dump(mode="json")
            await session.commit()
    except Exception as exc:  # noqa: BLE001
        async with factory() as session:
            job = await session.get(PublishJobRow, job_id)
            if job is not None:
                job.status = "failed"
                job.error_message = str(exc)
                await session.commit()
