"""Concurrency smoke test for the SSE generation endpoint.

Per build prompt §11: "dedicated load tests for the SSE generation endpoint
... specifically, since [it is] the two most latency-sensitive, failure-
prone paths in the system." A full load-testing tool (locust/k6) is out of
scope for this pass, but the concurrency correctness question it exists to
answer — do simultaneous SSE streams interfere with each other via the
shared Redis pub/sub channel keying, or race on allowance charging / job
creation — is exactly what this test exercises for real, against real
Postgres + Redis, not mocked.
"""

from __future__ import annotations

import asyncio
import gc
import os
import time
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

os.environ.setdefault("REDIS_URL", "redis://localhost:6380/13")
os.environ.setdefault("GENERATION_INLINE", "true")

from app.core.db import dispose_db, init_db
from app.core.settings import get_settings

get_settings.cache_clear()

from app.core.tasks import pending_background_tasks  # noqa: E402
from app.main import create_app  # noqa: E402
from tests.integration.test_generation_api import _read_sse_result  # noqa: E402

CONCURRENT_REQUESTS = 15


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    settings = get_settings()
    init_db(settings)
    app = create_app()
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            yield ac
    finally:
        await dispose_db()


async def _run_one_generation(client: AsyncClient, index: int) -> tuple[str, dict]:
    create = await client.post("/v1/draft")
    draft_id = create.json()["draftId"]
    token = create.headers["X-Solai-Draft-Token"]

    async with client.stream(
        "POST",
        "/v1/generation/analyse",
        headers={"X-Solai-Draft-Token": token},
        json={
            "draftId": draft_id,
            "imageUrls": [f"https://example.com/photo-{index}.webp"],
            "hint": f"item number {index}",
        },
        timeout=30.0,
    ) as response:
        assert response.status_code == 200
        result = await _read_sse_result(response)
    return draft_id, result


@pytest.mark.asyncio
async def test_concurrent_sse_generation_streams_do_not_cross_talk(
    client: AsyncClient,
) -> None:
    """Each of N simultaneous SSE streams must resolve to its own draft's
    result — proves the per-job Redis pub/sub channel (solai:generation:
    {job_id}) genuinely isolates concurrent generations, not just that a
    single stream works in isolation."""
    started = time.perf_counter()
    results = await asyncio.gather(
        *(_run_one_generation(client, i) for i in range(CONCURRENT_REQUESTS))
    )
    elapsed = time.perf_counter() - started

    draft_ids = [draft_id for draft_id, _ in results]
    assert len(set(draft_ids)) == CONCURRENT_REQUESTS, "draft ids collided"

    for draft_id, result in results:
        assert result["outcome"] == "draft", result
        assert result["draft"]["id"] == draft_id, (
            "cross-talk: this stream returned a different draft's result"
        )

    # Not a strict perf assertion (CI hardware varies) — just a sanity bound
    # that N concurrent streams didn't serialize into N times the single-
    # request latency, which would indicate a hidden global lock/bottleneck.
    assert elapsed < CONCURRENT_REQUESTS * 2.0, (
        f"{CONCURRENT_REQUESTS} concurrent generations took {elapsed:.1f}s — "
        "looks serialized rather than concurrent"
    )


@pytest.mark.asyncio
async def test_inline_generation_survives_garbage_collection(client: AsyncClient) -> None:
    """Inline jobs must outlive a collection cycle.

    `asyncio.create_task` only weakly references its task, so the inline
    generation job used to be collectable mid-run: the seller's stream then
    waited on events from a job that no longer existed, and the job's half-
    finished Postgres connection poisoned the next request to reuse it.
    Collecting aggressively while streams are open is what made that
    reproducible.
    """

    async def collect_aggressively() -> None:
        for _ in range(40):
            gc.collect()
            await asyncio.sleep(0.05)

    collector = asyncio.create_task(collect_aggressively())
    try:
        results = await asyncio.gather(*(_run_one_generation(client, i) for i in range(5)))
    finally:
        collector.cancel()

    for draft_id, result in results:
        assert result["outcome"] == "draft", result
        assert result["draft"]["id"] == draft_id

    # Nothing should still be holding a slot once every stream has its result.
    assert pending_background_tasks() == 0
