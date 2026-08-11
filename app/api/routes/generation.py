"""Generation API — start jobs and stream progress over SSE."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

from arq import ArqRedis
from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.registry import get_providers
from app.api.deps import AppSettings, ArqPool, DbSession, DraftToken
from app.core.db import get_session_factory
from app.core.errors import NotFoundError, UnauthorizedError, ValidationAppError
from app.core.security import hash_token, new_id
from app.core.settings import Settings
from app.models.draft import DraftRow
from app.models.generation import GenerationJobRow
from app.schemas.generation import (
    AnalyseAndBuildInput,
    RegenerateScenesInput,
    RewriteDescriptionInput,
    RewriteDescriptionResult,
)
from app.services.generation import GenerationOrchestrator, subject_key_for_token
from app.services.generation_events import generation_channel
from app.workers.jobs import run_generation_analyse_job, run_generation_scenes_job

router = APIRouter(prefix="/v1/generation", tags=["generation"])


async def _require_draft(session: AsyncSession, draft_id: str, token: str) -> DraftRow:
    row = await session.get(DraftRow, draft_id)
    if row is None:
        raise NotFoundError("Not found")
    if row.session_token_hash != hash_token(token):
        raise UnauthorizedError("Draft session does not own this draft")
    return row


async def _dispatch_analyse(
    settings: Settings, pool: ArqRedis | None, job_id: str, subject: str
) -> None:
    if settings.generation_inline or pool is None:
        asyncio.create_task(run_generation_analyse_job(job_id, subject))
    else:
        await pool.enqueue_job("arq_run_generation_analyse_job", job_id, subject)


async def _dispatch_scenes(
    settings: Settings,
    pool: ArqRedis | None,
    job_id: str,
    subject: str,
    body: RegenerateScenesInput,
) -> None:
    if settings.generation_inline or pool is None:
        asyncio.create_task(run_generation_scenes_job(job_id, subject, body))
    else:
        await pool.enqueue_job(
            "arq_run_generation_scenes_job", job_id, subject, body.model_dump(mode="json")
        )


@router.post("/analyse")
async def analyse_and_build(
    body: AnalyseAndBuildInput,
    request: Request,
    session: DbSession,
    token: DraftToken,
    settings: AppSettings,
    arq_pool: ArqPool,
) -> StreamingResponse:
    if not body.draftId:
        raise ValidationAppError("draftId is required", code="missing_draft_id")
    await _require_draft(session, body.draftId, token)

    job = GenerationJobRow(
        id=new_id(),
        draft_id=body.draftId,
        idempotency_key=body.idempotencyKey,
        kind="analyse",
        status="queued",
        charged_allowance=False,
        input_payload=body.model_dump(mode="json"),
    )
    session.add(job)
    await session.flush()
    job_id = job.id
    subject = subject_key_for_token(token)
    await session.commit()

    # Inline (asyncio.create_task) for local/dev; Arq worker takes over when
    # GENERATION_INLINE=false, so generation survives an API restart / the
    # seller backgrounding the tab.
    await _dispatch_analyse(settings, arq_pool, job_id, subject)

    return StreamingResponse(
        _sse_stream(request, settings, job_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
            "X-Solai-Generation-Job-Id": job_id,
        },
    )


async def _sse_stream(
    request: Request, settings: Settings, job_id: str
) -> AsyncIterator[str]:
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    pubsub = redis.pubsub()
    await pubsub.subscribe(generation_channel(job_id))
    try:
        # Replay result if job already finished (reconnect / race).
        factory = get_session_factory()
        async with factory() as session:
            job = await session.get(GenerationJobRow, job_id)
            if job and job.result_payload:
                yield _sse("result", {"type": "result", "result": job.result_payload})
                return

        while True:
            if await request.is_disconnected():
                break
            message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
            if message is None:
                yield ": keepalive\n\n"
                continue
            data = message.get("data")
            if not isinstance(data, str):
                continue
            payload = json.loads(data)
            event_type = payload.get("type", "message")
            yield _sse(event_type, payload)
            if event_type == "result":
                break
    finally:
        await pubsub.unsubscribe(generation_channel(job_id))
        await pubsub.aclose()
        await redis.aclose()


def _sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload)}\n\n"


@router.post("/rewrite", response_model=RewriteDescriptionResult)
async def rewrite_description(
    body: RewriteDescriptionInput,
    session: DbSession,
    token: DraftToken,
    settings: AppSettings,
) -> RewriteDescriptionResult:
    await _require_draft(session, body.draft.id, token)
    job = GenerationJobRow(
        id=new_id(),
        draft_id=body.draft.id,
        idempotency_key=body.idempotencyKey,
        kind="rewrite",
        status="running",
        charged_allowance=False,
        input_payload=body.model_dump(mode="json"),
    )
    session.add(job)
    await session.flush()
    orch = GenerationOrchestrator(session, get_providers(), settings)
    result = await orch.rewrite_description(
        input_data=body,
        subject_key=subject_key_for_token(token),
        job_id=job.id,
    )
    job.status = "succeeded"
    job.charged_allowance = True
    job.result_payload = result.model_dump(mode="json")
    return result


@router.post("/scenes")
async def regenerate_scenes(
    body: RegenerateScenesInput,
    request: Request,
    session: DbSession,
    token: DraftToken,
    settings: AppSettings,
    arq_pool: ArqPool,
) -> StreamingResponse:
    await _require_draft(session, body.draft.id, token)
    job = GenerationJobRow(
        id=new_id(),
        draft_id=body.draft.id,
        idempotency_key=body.idempotencyKey,
        kind="scenes",
        status="queued",
        charged_allowance=False,
        input_payload=body.model_dump(mode="json"),
    )
    session.add(job)
    await session.flush()
    job_id = job.id
    subject = subject_key_for_token(token)
    await session.commit()

    await _dispatch_scenes(settings, arq_pool, job_id, subject, body)

    return StreamingResponse(
        _sse_stream(request, settings, job_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
            "X-Solai-Generation-Job-Id": job_id,
        },
    )
