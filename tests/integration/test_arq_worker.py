"""End-to-end proof that publish/generation jobs actually flow through Arq
when generation_inline=False — not just that the wiring "looks right".

Starts a real arq.worker.Worker in burst mode against the same Redis queue
the API enqueues into, so this exercises the genuine durability guarantee:
the job survives being handed off to a separate process/worker rather than
running inline in the request-handling process.
"""

from __future__ import annotations

import asyncio
import os
import secrets
from collections.abc import AsyncIterator
from datetime import datetime, timezone

import pytest
from arq.worker import Worker
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis

os.environ.setdefault("APP_SECRET_KEY", "test-secret-key-16-chars")
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://solai:solai@localhost:5433/solai",
)
os.environ.setdefault("REDIS_URL", "redis://localhost:6380/8")
os.environ.setdefault("S3_ENDPOINT_URL", "http://localhost:9000")
os.environ.setdefault("S3_ACCESS_KEY_ID", "solai")
os.environ.setdefault("S3_SECRET_ACCESS_KEY", "solai_secret")
os.environ.setdefault("S3_BUCKET", "solai-drafts")
os.environ.setdefault("S3_PUBLIC_BASE_URL", "http://localhost:9000/solai-drafts")
os.environ["GENERATION_INLINE"] = "false"

from app.core.db import dispose_db, init_db
from app.core.settings import get_settings
from app.otp.fake import DEV_OTP_CODE
from app.workers.client import create_arq_pool
from app.workers.jobs import (
    arq_run_generation_analyse_job,
    arq_run_generation_scenes_job,
    arq_run_publish_job,
)

get_settings.cache_clear()

from app.main import create_app  # noqa: E402


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    settings = get_settings()
    assert settings.generation_inline is False
    init_db(settings)
    app = create_app()
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    app.state.redis = redis
    app.state.settings = settings
    # Mirror app.main.lifespan's pool creation — the test transport bypasses
    # the real lifespan, so this is set up manually here, same as redis above.
    app.state.arq_pool = await create_arq_pool(settings)
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            yield ac
    finally:
        await app.state.arq_pool.aclose()
        await redis.aclose()
        await dispose_db()


async def _create_shop_with_draft(client: AsyncClient, phone: str) -> tuple[str, str]:
    create = await client.post("/v1/draft")
    draft_id = create.json()["draftId"]
    token = create.headers["X-Solai-Draft-Token"]
    headers = {"X-Solai-Draft-Token": token}

    await client.post("/v1/payout/otp/send", json={"phoneE164": phone, "channel": "sms"})
    await client.post(
        "/v1/payout/otp/verify", json={"phoneE164": phone, "code": DEV_OTP_CODE}
    )
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    account = await client.post(
        "/v1/payout/account",
        headers=headers,
        json={
            "draftId": draft_id,
            "phoneE164": phone,
            "shopName": "Arq Test Shop",
            "destination": {
                "rail": "mtn-momo",
                "maskedIdentifier": "+*** *** *099",
                "verifiedHolderName": "U. AMARA",
                "verifiedAt": now,
            },
            "consentVersion": "2026-08-01",
            "idempotencyKey": f"arq-{draft_id}",
        },
    )
    assert account.json()["ok"] is True, account.text
    return draft_id, token


@pytest.mark.asyncio
async def test_publish_job_runs_via_real_arq_worker_not_inline(client: AsyncClient) -> None:
    phone = f"+250788{secrets.randbelow(10_000_000):07d}"
    draft_id, token = await _create_shop_with_draft(client, phone)
    headers = {"X-Solai-Draft-Token": token}

    start = await client.post(f"/v1/publish/{draft_id}/start", headers=headers)
    assert start.status_code == 200, start.text
    assert start.json()["phase"] == "running"

    # PUBLISH_STAGES total ~1.8s of sleeps — wait past that with no worker
    # running at all. If dispatch had silently fallen back to inline
    # asyncio.create_task, the job would be done by now; it must not be.
    await asyncio.sleep(2.5)
    still_running = await client.get(f"/v1/publish/{draft_id}/status", headers=headers)
    assert still_running.json()["phase"] == "running", (
        "job progressed with no worker running — dispatch fell back to inline "
        "execution instead of genuinely enqueueing via Arq"
    )

    settings = get_settings()
    pool = await create_arq_pool(settings)
    try:
        worker = Worker(
            functions=[
                arq_run_generation_analyse_job,
                arq_run_generation_scenes_job,
                arq_run_publish_job,
            ],
            redis_pool=pool,
            burst=True,
            handle_signals=False,
            poll_delay=0.1,
        )
        await worker.main()
        await worker.close()
    finally:
        await pool.aclose()

    # Publish stages sleep briefly even once running — poll a few times.
    status = None
    for _ in range(40):
        polled = await client.get(f"/v1/publish/{draft_id}/status", headers=headers)
        status = polled.json()
        if status["phase"] != "running":
            break
        await asyncio.sleep(0.25)

    assert status is not None and status["phase"] == "done", status
    assert status["summary"]["shopSlug"]
