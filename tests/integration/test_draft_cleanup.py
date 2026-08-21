"""Proves the §10 anonymous-draft-retention default is actually enforced,
not just documented: a draft past the TTL and never migrated to a shop
loses both its DB row and its uploaded photos; a claimed or recent draft
is left alone."""

from __future__ import annotations

import os
import secrets
from datetime import datetime, timedelta, timezone

import pytest

os.environ.setdefault("REDIS_URL", "redis://localhost:6380/9")

from app.core.db import dispose_db, get_session_factory, init_db
from app.core.settings import get_settings
from app.models.draft import DraftRow
from app.schemas.draft import empty_draft_skeleton
from app.storage.s3 import S3StorageClient
from app.workers.cleanup import purge_expired_drafts

get_settings.cache_clear()


@pytest.fixture
async def db():
    settings = get_settings()
    init_db(settings)
    try:
        yield get_session_factory()
    finally:
        await dispose_db()


async def _insert_draft(factory, *, draft_id: str, shop_id: str | None, age_days: int) -> None:
    async with factory() as session:
        session.add(
            DraftRow(
                id=draft_id,
                session_token_hash="test-hash",
                shop_id=shop_id,
                payload=empty_draft_skeleton(draft_id).model_dump(mode="json"),
                created_at=datetime.now(timezone.utc) - timedelta(days=age_days),
            )
        )
        await session.commit()


@pytest.mark.asyncio
async def test_purge_deletes_only_expired_unclaimed_drafts(db) -> None:
    factory = db
    settings = get_settings()
    storage = S3StorageClient(settings)

    suffix = secrets.token_hex(6)
    expired_id = f"cleanup-expired-{suffix}"
    claimed_id = f"cleanup-claimed-{suffix}"
    recent_id = f"cleanup-recent-{suffix}"

    await _insert_draft(factory, draft_id=expired_id, shop_id=None, age_days=31)
    await _insert_draft(factory, draft_id=claimed_id, shop_id="some-shop", age_days=31)
    await _insert_draft(factory, draft_id=recent_id, shop_id=None, age_days=1)

    expired_key = f"drafts/{expired_id}/photo.jpg"
    storage.upload_bytes(key=expired_key, data=b"fake-jpeg", content_type="image/jpeg")

    # >= 1, not == 1: this suite runs against a shared, persistent dev DB, so
    # other genuinely-expired unclaimed drafts from earlier runs may exist —
    # the point of this assertion is that the mechanism fires, not the count.
    purged = await purge_expired_drafts()
    assert purged >= 1

    async with factory() as session:
        assert await session.get(DraftRow, expired_id) is None
        assert await session.get(DraftRow, claimed_id) is not None
        assert await session.get(DraftRow, recent_id) is not None

    remaining = storage._client.list_objects_v2(
        Bucket=settings.s3_bucket, Prefix=f"drafts/{expired_id}/"
    )
    assert remaining.get("KeyCount", 0) == 0
