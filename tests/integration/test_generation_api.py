import asyncio
import json
import os
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

# Common env defaults come from tests/conftest.py, imported before this
# module. Only this file's own REDIS_URL and GENERATION_INLINE are set here.
os.environ.setdefault("REDIS_URL", "redis://localhost:6380/1")
os.environ.setdefault("GENERATION_INLINE", "true")

from app.core.db import dispose_db, init_db
from app.core.settings import get_settings

get_settings.cache_clear()

from app.main import create_app  # noqa: E402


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


async def _read_sse_result(response: object) -> dict:
    """Parse httpx streaming response for the final result event."""
    assert hasattr(response, "aiter_lines")
    event_name = "message"
    data_lines: list[str] = []
    final: dict | None = None
    async for line in response.aiter_lines():  # type: ignore[attr-defined]
        if line.startswith("event:"):
            event_name = line[6:].strip()
            data_lines = []
        elif line.startswith("data:"):
            data_lines.append(line[5:].strip())
        elif line == "":
            if data_lines:
                payload = json.loads("\n".join(data_lines))
                if event_name == "result" or payload.get("type") == "result":
                    final = payload.get("result", payload)
                    break
            event_name = "message"
            data_lines = []
    assert final is not None, "No result event in SSE stream"
    return final


@pytest.mark.asyncio
async def test_analyse_happy_path(client: AsyncClient) -> None:
    create = await client.post("/v1/draft")
    draft_id = create.json()["draftId"]
    token = create.headers["X-Solai-Draft-Token"]
    headers = {"X-Solai-Draft-Token": token}

    async with client.stream(
        "POST",
        "/v1/generation/analyse",
        headers=headers,
        json={
            "draftId": draft_id,
            "imageUrls": ["https://example.com/photo.webp"],
            "hint": "beaded bracelet",
        },
        timeout=30.0,
    ) as response:
        assert response.status_code == 200, await response.aread()
        result = await _read_sse_result(response)

    assert result["outcome"] == "draft"
    assert result["draft"]["id"] == draft_id
    assert result["draft"]["title"]["en"]
    assert result["allowanceRemaining"] == 4


@pytest.mark.asyncio
async def test_draft_is_still_readable_and_saveable_after_generation(
    client: AsyncClient,
) -> None:
    """Generation stores a `_shareCaptions` sidecar in the draft payload. The
    wire Draft forbids extra fields, so reading the blob back naively 500s and
    the seller can never leave the Build screen. Autosave must also not drop
    the sidecar Share later depends on."""
    create = await client.post("/v1/draft")
    draft_id = create.json()["draftId"]
    token = create.headers["X-Solai-Draft-Token"]
    headers = {"X-Solai-Draft-Token": token}

    async with client.stream(
        "POST",
        "/v1/generation/analyse",
        headers=headers,
        json={
            "draftId": draft_id,
            "imageUrls": ["https://example.com/photo.webp"],
            "hint": "beaded bracelet",
        },
        timeout=30.0,
    ) as response:
        result = await _read_sse_result(response)
    assert result["outcome"] == "draft"

    got = await client.get(f"/v1/draft/{draft_id}", headers=headers)
    assert got.status_code == 200, got.text
    draft = got.json()["draft"]
    assert "_shareCaptions" not in draft, "sidecar must not leak onto the wire"

    draft["stock"] = 7
    saved = await client.put(f"/v1/draft/{draft_id}", headers=headers, json={"draft": draft})
    assert saved.status_code == 200, saved.text

    reread = await client.get(f"/v1/draft/{draft_id}", headers=headers)
    assert reread.status_code == 200, reread.text
    assert reread.json()["draft"]["stock"] == 7


@pytest.mark.asyncio
async def test_dropped_stream_resumes_the_same_job_without_replaying_seen_events(
    client: AsyncClient,
) -> None:
    """A seller who backgrounds the tab must come back to the same generation.

    Dropping the response only ends the connection — the job keeps running — so
    reattaching by job id with the last event id seen has to continue the
    stream, never restart the work or re-charge the allowance.
    """
    create = await client.post("/v1/draft")
    draft_id = create.json()["draftId"]
    token = create.headers["X-Solai-Draft-Token"]
    headers = {"X-Solai-Draft-Token": token}

    seen_ids: list[int] = []
    async with client.stream(
        "POST",
        "/v1/generation/analyse",
        headers=headers,
        json={
            "draftId": draft_id,
            "imageUrls": ["https://example.com/photo.webp"],
            "hint": "beaded bracelet",
        },
        timeout=30.0,
    ) as response:
        assert response.status_code == 200
        job_id = response.headers["X-Solai-Generation-Job-Id"]
        async for line in response.aiter_lines():
            if line.startswith("id:"):
                seen_ids.append(int(line[3:].strip()))
                if len(seen_ids) >= 2:
                    break  # simulate the connection dying mid-generation

    assert seen_ids, "stream emitted no identified events to resume from"
    last_seen = seen_ids[-1]

    resumed_ids: list[int] = []
    async with client.stream(
        "GET",
        f"/v1/generation/jobs/{job_id}/events",
        headers={**headers, "Last-Event-ID": str(last_seen)},
        timeout=30.0,
    ) as response:
        assert response.status_code == 200
        assert response.headers["X-Solai-Generation-Job-Id"] == job_id
        collected = []
        event_name = "message"
        async for line in response.aiter_lines():
            if line.startswith("id:"):
                resumed_ids.append(int(line[3:].strip()))
            elif line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                payload = json.loads(line[5:].strip())
                collected.append(payload)
                if event_name == "result" or payload.get("type") == "result":
                    result = payload.get("result", payload)
                    break

    assert all(i > last_seen for i in resumed_ids), (
        f"resume replayed already-seen events: {resumed_ids} after {last_seen}"
    )
    assert result["outcome"] == "draft"
    assert result["draft"]["id"] == draft_id
    # One generation, one charge — the resume must not look like a second run.
    assert result["allowanceRemaining"] == 4


@pytest.mark.asyncio
async def test_resume_rejects_a_job_belonging_to_another_draft_session(
    client: AsyncClient,
) -> None:
    create = await client.post("/v1/draft")
    draft_id = create.json()["draftId"]
    token = create.headers["X-Solai-Draft-Token"]

    async with client.stream(
        "POST",
        "/v1/generation/analyse",
        headers={"X-Solai-Draft-Token": token},
        json={"draftId": draft_id, "imageUrls": [], "descriptionOnly": True},
        timeout=30.0,
    ) as response:
        job_id = response.headers["X-Solai-Generation-Job-Id"]
        await _read_sse_result(response)

    other = await client.post("/v1/draft")
    other_token = other.headers["X-Solai-Draft-Token"]
    denied = await client.get(
        f"/v1/generation/jobs/{job_id}/events",
        headers={"X-Solai-Draft-Token": other_token},
    )
    assert denied.status_code == 401, denied.text


@pytest.mark.asyncio
async def test_analyse_blocked(client: AsyncClient) -> None:
    create = await client.post("/v1/draft")
    draft_id = create.json()["draftId"]
    token = create.headers["X-Solai-Draft-Token"]

    async with client.stream(
        "POST",
        "/v1/generation/analyse",
        headers={"X-Solai-Draft-Token": token},
        json={
            "draftId": draft_id,
            "imageUrls": ["https://example.com/photo.webp"],
            "hint": "nike original sneakers",
        },
        timeout=30.0,
    ) as response:
        result = await _read_sse_result(response)

    assert result["outcome"] == "blocked"
    assert "rule" in result


@pytest.mark.asyncio
async def test_analyse_unclear_with_neither_photo_nor_description(
    client: AsyncClient,
) -> None:
    create = await client.post("/v1/draft")
    draft_id = create.json()["draftId"]
    token = create.headers["X-Solai-Draft-Token"]

    async with client.stream(
        "POST",
        "/v1/generation/analyse",
        headers={"X-Solai-Draft-Token": token},
        json={"draftId": draft_id, "imageUrls": [], "descriptionOnly": True},
        timeout=30.0,
    ) as response:
        result = await _read_sse_result(response)

    assert result["outcome"] == "unclear"


@pytest.mark.asyncio
async def test_description_only_build_reaches_a_draft(client: AsyncClient) -> None:
    """"Describe it instead" is an offered route off the Capture screen, so a
    hint with no photo must produce a draft — returning `unclear` there is a
    dead end the seller cannot act on (there is no photo to retake)."""
    create = await client.post("/v1/draft")
    draft_id = create.json()["draftId"]
    token = create.headers["X-Solai-Draft-Token"]

    async with client.stream(
        "POST",
        "/v1/generation/analyse",
        headers={"X-Solai-Draft-Token": token},
        json={
            "draftId": draft_id,
            "imageUrls": [],
            "descriptionOnly": True,
            "hint": "hand-strung beaded bracelet in terracotta",
        },
        timeout=30.0,
    ) as response:
        result = await _read_sse_result(response)

    assert result["outcome"] == "draft", result
    assert result["draft"]["id"] == draft_id
    assert result["draft"]["title"]["en"]
