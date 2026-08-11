"""Generation API — start jobs and stream progress over SSE."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.registry import get_providers
from app.api.deps import AppSettings, DbSession, DraftToken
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
from app.services.generation_events import (
    generation_channel,
    publish_generation_event,
    publish_generation_result,
)

router = APIRouter(prefix="/v1/generation", tags=["generation"])


async def _require_draft(session: AsyncSession, draft_id: str, token: str) -> DraftRow:
    row = await session.get(DraftRow, draft_id)
    if row is None:
        raise NotFoundError("Not found")
    if row.session_token_hash != hash_token(token):
        raise UnauthorizedError("Draft session does not own this draft")
    return row


async def _run_analyse_job(job_id: str, subject_key: str, settings: Settings) -> None:
    """Execute analyse job (inline worker path). Arq worker calls the same orchestrator."""
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    factory = get_session_factory()
    try:
        async with factory() as session:
            job = await session.get(GenerationJobRow, job_id)
            if job is None:
                return
            job.status = "running"
            await session.commit()

            async def sink(event: Any) -> None:
                await publish_generation_event(redis, job_id, event)

            orch = GenerationOrchestrator(
                session, get_providers(), settings, publish=sink
            )
            input_data = AnalyseAndBuildInput.model_validate(job.input_payload)
            result = await orch.analyse_and_build(
                job=job, input_data=input_data, subject_key=subject_key
            )
            await session.commit()
            await publish_generation_result(redis, job_id, result.model_dump(mode="json"))
    except Exception as exc:  # noqa: BLE001
        async with factory() as session:
            job = await session.get(GenerationJobRow, job_id)
            if job is not None:
                job.status = "failed"
                job.error_message = str(exc)
                job.result_payload = {
                    "outcome": "error",
                    "message": str(exc),
                    "chargedAllowance": bool(job.charged_allowance),
                }
                await session.commit()
                await publish_generation_result(redis, job_id, job.result_payload)
    finally:
        await redis.aclose()


@router.post("/analyse")
async def analyse_and_build(
    body: AnalyseAndBuildInput,
    request: Request,
    session: DbSession,
    token: DraftToken,
    settings: AppSettings,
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

    # Inline execution for local/dev (Arq worker takes over when GENERATION_INLINE=false).
    if settings.generation_inline:
        asyncio.create_task(_run_analyse_job(job_id, subject, settings))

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

    async def run() -> None:
        redis = Redis.from_url(settings.redis_url, decode_responses=True)
        factory = get_session_factory()
        try:
            async with factory() as sess:
                j = await sess.get(GenerationJobRow, job_id)
                if j is None:
                    return
                j.status = "running"

                async def sink(event: Any) -> None:
                    await publish_generation_event(redis, job_id, event)

                orch = GenerationOrchestrator(
                    sess, get_providers(), settings, publish=sink
                )
                result = await orch.regenerate_scenes(
                    input_data=body, subject_key=subject, job_id=job_id
                )
                j.status = "succeeded"
                j.charged_allowance = True
                j.result_payload = result
                await sess.commit()
                await publish_generation_result(redis, job_id, result)
        finally:
            await redis.aclose()

    if settings.generation_inline:
        asyncio.create_task(run())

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
