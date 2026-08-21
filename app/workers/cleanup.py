"""Nightly housekeeping jobs — cron-only, no inline dev-path counterpart
since nothing in a request handler needs to trigger these synchronously."""

from __future__ import annotations

import structlog
from datetime import datetime, timedelta, timezone

from app.core.db import session_scope
from app.core.settings import get_settings
from app.repositories.draft import DraftRepository
from app.storage.s3 import S3StorageClient

logger = structlog.get_logger(__name__)


async def purge_expired_drafts() -> int:
    """Deletes anonymous drafts that were never migrated to a shop, once
    they're older than `draft_cookie_max_age_seconds` (§10 default: 30 days).
    A draft's uploaded photos live under the same `drafts/{draft_id}/` S3
    prefix regardless of how many the seller added, so the object storage
    side of this is a prefix delete rather than parsing the draft payload
    for individual URLs."""
    settings = get_settings()
    storage = S3StorageClient(settings)
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=settings.draft_cookie_max_age_seconds)

    purged = 0
    async with session_scope() as session:
        repo = DraftRepository(session)
        expired = await repo.list_expired_unclaimed(older_than=cutoff)
        for draft in expired:
            storage.delete_prefix(f"drafts/{draft.id}/")
            await repo.delete(draft)
            purged += 1

    if purged:
        logger.info("expired_drafts_purged", count=purged)
    return purged


async def arq_purge_expired_drafts(ctx: dict) -> None:
    await purge_expired_drafts()


__all__ = ["purge_expired_drafts", "arq_purge_expired_drafts"]
