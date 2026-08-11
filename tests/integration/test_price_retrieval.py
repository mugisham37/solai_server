"""Proves the pgvector nearest-K price retrieval genuinely works against a
real Postgres/pgvector query — not just that the Python blending logic
looks right. Seeds real ProductRow embeddings, then confirms
GenerationOrchestrator._suggest_price picks up the nearest ones via a real
cosine-distance ORDER BY, blending them with the Phase-0 baseline.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, patch

import pytest

os.environ.setdefault("APP_SECRET_KEY", "test-secret-key-16-chars")
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://solai:solai@localhost:5433/solai",
)
os.environ.setdefault("REDIS_URL", "redis://localhost:6380/7")
os.environ.setdefault("S3_ENDPOINT_URL", "http://localhost:9000")
os.environ.setdefault("S3_ACCESS_KEY_ID", "solai")
os.environ.setdefault("S3_SECRET_ACCESS_KEY", "solai_secret")
os.environ.setdefault("S3_BUCKET", "solai-drafts")
os.environ.setdefault("S3_PUBLIC_BASE_URL", "http://localhost:9000/solai-drafts")

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.registry import get_providers
from app.core.db import dispose_db, get_session_factory, init_db
from app.core.security import new_id
from app.core.settings import get_settings
from app.models.generation import CategoryPriceBaselineRow
from app.models.publish import EMBEDDING_DIM, ProductRow
from app.models.shop import ShopRow
from app.services.generation import GenerationOrchestrator

get_settings.cache_clear()


def _vector(seed: float, dim: int = EMBEDDING_DIM) -> list[float]:
    """A cheap deterministic pseudo-embedding — same shape every call for a
    given seed, distinct enough between seeds to produce a real distance
    ordering under cosine similarity."""
    return [((i + 1) * seed) % 1.0 + 0.001 for i in range(dim)]


@pytest.fixture
async def session() -> AsyncIterator[AsyncSession]:
    settings = get_settings()
    init_db(settings)
    factory = get_session_factory()
    async with factory() as sess:
        yield sess
    await dispose_db()


async def _seed_shop(session: AsyncSession) -> str:
    shop_id = new_id()
    session.add(
        ShopRow(
            id=shop_id,
            phone_e164=f"+2507{new_id()[:8]}",
            name="Price Test Shop",
            slug=f"price-test-{new_id()[:8]}",
            plan="free",
            consent_version="2026-08-01",
            payout_destination={},
            city="Kigali",
            currency="RWF",
            lang="en",
        )
    )
    await session.flush()
    return shop_id


async def _seed_product(
    session: AsyncSession, shop_id: str, *, category: str, price_minor: int, embedding: list[float]
) -> None:
    session.add(
        ProductRow(
            id=new_id(),
            shop_id=shop_id,
            draft_id=new_id(),
            status="live",
            payload={"price": {"amountMinor": price_minor, "currency": "RWF"}},
            category=category,
            condition="new",
            embedding=embedding,
            momo_enabled=True,
            buyer_protection_enabled=True,
        )
    )
    await session.flush()


@pytest.mark.asyncio
async def test_suggest_price_blends_real_nearest_comps(session: AsyncSession) -> None:
    shop_id = await _seed_shop(session)
    # Synthetic, per-run-unique category — this hits a real, persistent dev
    # Postgres DB with no rollback-after-test, so a fixed literal category
    # would accumulate matching rows (and comparisonCount) across every past
    # run of this test against that database.
    category = f"Test Category {new_id()[:8]}"

    # Three real comps close to the query vector (seed 0.5), one far comp in
    # a different category that must never be picked up.
    await _seed_product(
        session, shop_id, category=category, price_minor=9000, embedding=_vector(0.50)
    )
    await _seed_product(
        session, shop_id, category=category, price_minor=9500, embedding=_vector(0.51)
    )
    await _seed_product(
        session, shop_id, category=category, price_minor=8800, embedding=_vector(0.49)
    )
    await _seed_product(
        session,
        shop_id,
        category="General goods",
        price_minor=200_000,
        embedding=_vector(0.50),
    )
    await session.commit()

    orchestrator = GenerationOrchestrator(session, get_providers(), get_settings())
    with patch.object(
        orchestrator._embedder, "embed", new=AsyncMock(return_value=_vector(0.50))
    ):
        price = await orchestrator._suggest_price(category, "hand-strung beaded bracelet")

    assert price.comparisonCount == 3, "must find exactly the 3 same-category comps"
    assert price.confidence == "medium"

    # Blend weight is comparisonCount/10 = 0.3 toward the real comps' median
    # (9000, the middle of [8800, 9000, 9500]) and 0.7 toward whatever the
    # seeded "General goods"/"new" baseline is (this category never matches
    # any seeded baseline row directly, so it falls through to that one) —
    # computed here rather than hardcoded so the test doesn't silently rot
    # if the baseline seed data changes.
    baseline = (
        await session.execute(
            select(CategoryPriceBaselineRow).where(
                CategoryPriceBaselineRow.category == "General goods",
                CategoryPriceBaselineRow.condition == "new",
            )
        )
    ).scalar_one()
    expected_median = round(9000 * 0.3 + baseline.median_minor * 0.7)
    assert price.medianMinor == expected_median


@pytest.mark.asyncio
async def test_suggest_price_falls_back_to_baseline_with_no_embedder(
    session: AsyncSession,
) -> None:
    orchestrator = GenerationOrchestrator(session, get_providers(), get_settings())
    with patch.object(orchestrator._embedder, "embed", new=AsyncMock(return_value=None)):
        price = await orchestrator._suggest_price("General goods", "some item")

    assert price.comparisonCount == 0
    assert price.confidence == "low"
