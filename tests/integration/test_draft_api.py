import os
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

os.environ.setdefault("APP_SECRET_KEY", "test-secret-key-16-chars")
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://solai:solai@localhost:5433/solai",
)
os.environ.setdefault("REDIS_URL", "redis://localhost:6380/1")
os.environ.setdefault("S3_ENDPOINT_URL", "http://localhost:9000")
os.environ.setdefault("S3_ACCESS_KEY_ID", "solai")
os.environ.setdefault("S3_SECRET_ACCESS_KEY", "solai_secret")
os.environ.setdefault("S3_BUCKET", "solai-drafts")
os.environ.setdefault("S3_PUBLIC_BASE_URL", "http://localhost:9000/solai-drafts")

from app.core.db import dispose_db, init_db
from app.core.settings import get_settings

get_settings.cache_clear()

from app.main import create_app  # noqa: E402
from app.schemas.draft import Draft, empty_draft_skeleton  # noqa: E402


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


@pytest.mark.asyncio
async def test_create_get_put_draft_roundtrip(client: AsyncClient) -> None:
    create = await client.post("/v1/draft")
    assert create.status_code == 200, create.text
    draft_id = create.json()["draftId"]
    token = create.headers.get("X-Solai-Draft-Token")
    assert token

    headers = {"X-Solai-Draft-Token": token}
    got = await client.get(f"/v1/draft/{draft_id}", headers=headers)
    assert got.status_code == 200, got.text
    draft = Draft.model_validate(got.json()["draft"])
    assert draft.id == draft_id

    updated = draft.model_copy(update={"title": {**draft.title, "en": "Updated title"}})
    put = await client.put(
        f"/v1/draft/{draft_id}",
        headers=headers,
        json={"draft": updated.model_dump(mode="json")},
    )
    assert put.status_code == 200, put.text
    assert put.json() == {"ok": True}

    got2 = await client.get(f"/v1/draft/{draft_id}", headers=headers)
    assert got2.json()["draft"]["title"]["en"] == "Updated title"


@pytest.mark.asyncio
async def test_put_rejects_unlocked_original(client: AsyncClient) -> None:
    create = await client.post("/v1/draft")
    draft_id = create.json()["draftId"]
    token = create.headers["X-Solai-Draft-Token"]
    headers = {"X-Solai-Draft-Token": token}

    draft = empty_draft_skeleton(draft_id).model_dump(mode="json")
    draft["images"]["original"]["locked"] = False
    put = await client.put(
        f"/v1/draft/{draft_id}",
        headers=headers,
        json={"draft": draft},
    )
    assert put.status_code == 422


@pytest.mark.asyncio
async def test_unauthorized_without_token(client: AsyncClient) -> None:
    create = await client.post("/v1/draft")
    draft_id = create.json()["draftId"]
    settings = get_settings()
    init_db(settings)
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as bare:
        got = await bare.get(f"/v1/draft/{draft_id}")
        assert got.status_code == 401


@pytest.mark.asyncio
async def test_upload_url_rejects_bad_type(client: AsyncClient) -> None:
    create = await client.post("/v1/draft")
    draft_id = create.json()["draftId"]
    token = create.headers["X-Solai-Draft-Token"]
    res = await client.post(
        f"/v1/draft/{draft_id}/upload-url",
        headers={"X-Solai-Draft-Token": token},
        json={"fileName": "malware.exe", "fileSize": 100},
    )
    assert res.status_code == 400
    assert res.json()["code"] == "unsupported_type"


@pytest.mark.asyncio
async def test_upload_url_rejects_too_large(client: AsyncClient) -> None:
    create = await client.post("/v1/draft")
    draft_id = create.json()["draftId"]
    token = create.headers["X-Solai-Draft-Token"]
    res = await client.post(
        f"/v1/draft/{draft_id}/upload-url",
        headers={"X-Solai-Draft-Token": token},
        json={"fileName": "photo.jpg", "fileSize": 20 * 1024 * 1024},
    )
    assert res.status_code == 400
    assert res.json()["code"] == "file_too_large"


@pytest.mark.asyncio
async def test_upload_url_ok(client: AsyncClient) -> None:
    create = await client.post("/v1/draft")
    draft_id = create.json()["draftId"]
    token = create.headers["X-Solai-Draft-Token"]
    res = await client.post(
        f"/v1/draft/{draft_id}/upload-url",
        headers={"X-Solai-Draft-Token": token},
        json={"fileName": "photo.webp", "contentType": "image/webp", "fileSize": 1024},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert "uploadUrl" in body
    assert "publicUrl" in body
    assert draft_id in body["publicUrl"]
