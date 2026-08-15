"""Integration tests for publish + share."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from datetime import datetime, timezone

import pytest
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis

# Common env defaults come from tests/conftest.py, imported before this
# module. Only this file's own REDIS_URL is set here.
os.environ.setdefault("REDIS_URL", "redis://localhost:6380/3")

from app.core.db import dispose_db, init_db
from app.core.settings import get_settings
from app.otp.fake import DEV_OTP_CODE

get_settings.cache_clear()

from app.main import create_app  # noqa: E402


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    settings = get_settings()
    init_db(settings)
    app = create_app()
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    app.state.redis = redis
    app.state.settings = settings
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            yield ac
    finally:
        await redis.aclose()
        await dispose_db()


async def _create_shop_with_draft(client: AsyncClient, phone: str) -> tuple[str, str]:
    create = await client.post("/v1/draft")
    draft_id = create.json()["draftId"]
    token = create.headers["X-Solai-Draft-Token"]
    headers = {"X-Solai-Draft-Token": token}

    await client.post(
        "/v1/payout/otp/send",
        json={"phoneE164": phone, "channel": "sms"},
    )
    await client.post(
        "/v1/payout/otp/verify",
        json={"phoneE164": phone, "code": DEV_OTP_CODE},
    )
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    account = await client.post(
        "/v1/payout/account",
        headers=headers,
        json={
            "draftId": draft_id,
            "phoneE164": phone,
            "shopName": "Amara Beads",
            "destination": {
                "rail": "mtn-momo",
                "maskedIdentifier": "+*** *** *099",
                "verifiedHolderName": "U. AMARA",
                "verifiedAt": now,
            },
            "consentVersion": "2026-08-01",
            "idempotencyKey": f"pub-{draft_id}",
        },
    )
    assert account.json()["ok"] is True, account.text
    return draft_id, token


@pytest.mark.asyncio
async def test_publish_and_share_flow(client: AsyncClient) -> None:
    draft_id, token = await _create_shop_with_draft(
        client, f"+250788{__import__('secrets').randbelow(10_000_000):07d}"
    )
    headers = {"X-Solai-Draft-Token": token}

    start = await client.post(f"/v1/publish/{draft_id}/start", headers=headers)
    assert start.status_code == 200, start.text
    body = start.json()
    assert body["phase"] in {"running", "done"}

    # Poll until done (stages are short in test env).
    status = body
    for _ in range(40):
        if status["phase"] != "running":
            break
        await asyncio.sleep(0.25)
        polled = await client.get(f"/v1/publish/{draft_id}/status", headers=headers)
        status = polled.json()

    assert status["phase"] == "done", status
    assert status["summary"]["shopSlug"]
    assert status["summary"]["shopUrl"].startswith("https://solai.shop/")

    # Idempotent restart
    again = await client.post(f"/v1/publish/{draft_id}/start", headers=headers)
    assert again.json()["phase"] == "done"

    # Reserved slug rejected
    reserved = await client.get(
        f"/v1/publish/{draft_id}/slug",
        params={"slug": "admin"},
        headers=headers,
    )
    assert reserved.json()["available"] is False
    assert reserved.json()["reason"] == "reserved"

    # Share data
    share = await client.get(f"/v1/share/{draft_id}", headers=headers)
    assert share.status_code == 200, share.text
    share_body = share.json()
    assert share_body["summary"]["shopSlug"] == status["summary"]["shopSlug"]
    assert "en" in share_body["summary"]["captions"]
    assert share_body["checklist"]["family"] is False

    checklist = await client.post(
        f"/v1/share/{draft_id}/checklist",
        headers=headers,
        json={"id": "family", "checked": True},
    )
    assert checklist.json()["family"] is True

    # Slug change once
    unique_slug = f"amara-{__import__('secrets').token_hex(3)}"
    change = await client.post(
        f"/v1/publish/{draft_id}/slug",
        headers=headers,
        json={"slug": unique_slug},
    )
    assert change.json()["ok"] is True, change.text
    new_slug = change.json()["slug"]
    assert new_slug == unique_slug

    resolved = await client.get(f"/v1/publish/resolve/{new_slug}")
    assert resolved.json()["slug"] == new_slug

    # Old slug still resolves to current
    # (history has both — resolve returns current)
    # Second change blocked
    blocked = await client.post(
        f"/v1/publish/{draft_id}/slug",
        headers=headers,
        json={"slug": "amara-other"},
    )
    assert blocked.json()["ok"] is False
    assert blocked.json()["reason"] == "no-changes-left"


@pytest.mark.asyncio
async def test_slug_free_change_quota_survives_slug_reuse(client: AsyncClient) -> None:
    """Two shops registered under the same name must each get exactly one free
    slug change. slug_history is global and unique, so a shop whose reservation
    row was suppressed by another shop's history silently got two changes — and
    would also have had its traffic resolved to the other shop's slug."""
    import secrets

    for _ in range(2):
        phone = f"+250788{secrets.randbelow(10_000_000):07d}"
        draft_id, token = await _create_shop_with_draft(client, phone)
        headers = {"X-Solai-Draft-Token": token}
        await client.post(f"/v1/publish/{draft_id}/start", headers=headers)
        for _attempt in range(40):
            status = (
                await client.get(f"/v1/publish/{draft_id}/status", headers=headers)
            ).json()
            if status["phase"] in {"done", "failed"}:
                break
            await asyncio.sleep(0.05)
        assert status["phase"] == "done", status

        slug = status["summary"]["shopSlug"]
        # The shop's own slug must resolve to itself, never to an earlier owner.
        assert (await client.get(f"/v1/publish/resolve/{slug}")).json()["slug"] == slug

        first = await client.post(
            f"/v1/publish/{draft_id}/slug",
            headers=headers,
            json={"slug": f"amara-{secrets.token_hex(3)}"},
        )
        assert first.json()["ok"] is True, first.text

        second = await client.post(
            f"/v1/publish/{draft_id}/slug",
            headers=headers,
            json={"slug": f"amara-{secrets.token_hex(3)}"},
        )
        assert second.json()["ok"] is False, second.text
        assert second.json()["reason"] == "no-changes-left"


@pytest.mark.asyncio
async def test_reserved_slug_helper() -> None:
    from app.services.slug_rules import is_reserved_slug

    assert is_reserved_slug("nike")
    assert is_reserved_slug("nike-shop")
    assert is_reserved_slug("admin")
    assert not is_reserved_slug("amara-beads")


@pytest.mark.asyncio
async def test_publish_failure_before_final_commit_leaves_nothing_published(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The product row is only committed in run_publish_job's final commit,
    after session.add(product) — a crash after that add but before the commit
    (e.g. the DB/infra blipping) must roll back cleanly rather than leave a
    half-published product, per the frontend's "a failure means nothing was
    written" contract for the Live step."""
    import secrets as secrets_mod

    from sqlalchemy import select

    from app.core.db import get_session_factory
    from app.core.security import new_id
    from app.models.draft import DraftRow
    from app.models.publish import ProductRow, PublishJobRow
    from app.services import publish as publish_module

    draft_id, _token = await _create_shop_with_draft(
        client, f"+250788{secrets_mod.randbelow(10_000_000):07d}"
    )

    factory = get_session_factory()
    async with factory() as session:
        draft_row = await session.get(DraftRow, draft_id)
        assert draft_row is not None and draft_row.shop_id

        async def boom(*args: object, **kwargs: object) -> None:
            raise RuntimeError("simulated infra failure after product staged")

        # Patch the call that runs *after* session.add(product) but *before*
        # the final commit — proves a late failure still rolls the add back.
        monkeypatch.setattr(publish_module, "set_current_slug", boom)

        job = PublishJobRow(
            id=new_id(),
            draft_id=draft_id,
            shop_id=draft_row.shop_id,
            status="queued",
            progress=0,
            stages=publish_module._initial_stages("temp-slug"),
            slug="temp-slug",
        )
        session.add(job)
        await session.commit()
        job_id = job.id

    await publish_module.run_publish_job(job_id)

    async with factory() as session:
        refreshed = await session.get(PublishJobRow, job_id)
        assert refreshed is not None
        assert refreshed.status == "failed", refreshed.error_message

        product = (
            await session.execute(select(ProductRow).where(ProductRow.draft_id == draft_id))
        ).scalar_one_or_none()
        assert product is None, "product must not exist when the job failed before commit"
