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
from app.core.db import get_session_factory, session_scope
from app.core.errors import NotFoundError, UnauthorizedError, ValidationAppError
from app.core.security import hash_token, new_id
from app.core.settings import Settings
from app.core.tasks import spawn_background_task
from app.models.draft import DraftRow
from app.models.generation import GenerationJobRow
from app.schemas.generation import (
    AnalyseAndBuildInput,
    RegenerateScenesInput,
    RewriteDescriptionInput,
    RewriteDescriptionResult,
)
from app.services.generation import GenerationOrchestrator, subject_key_for_token
from app.services.generation_events import generation_channel, read_generation_events
from app.workers.jobs import run_generation_analyse_job, run_generation_scenes_job

router = APIRouter(prefix="/v1/generation", tags=["generation"])

# How long a stream stays silent before it falls back to reading the job row.
_TERMINAL_CHECK_SECONDS = 5.0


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
        spawn_background_task(
            run_generation_analyse_job(job_id, subject), name=f"generation-analyse:{job_id}"
        )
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
        spawn_background_task(
            run_generation_scenes_job(job_id, subject, body), name=f"generation-scenes:{job_id}"
        )
    else:
        await pool.enqueue_job(
            "arq_run_generation_scenes_job", job_id, subject, body.model_dump(mode="json")
        )


@router.post("/analyse")
async def analyse_and_build(
    body: AnalyseAndBuildInput,
    request: Request,
    token: DraftToken,
    settings: AppSettings,
    arq_pool: ArqPool,
) -> StreamingResponse:
    if not body.draftId:
        raise ValidationAppError("draftId is required", code="missing_draft_id")

    # Deliberately not the request-scoped DbSession dependency: FastAPI holds a
    # yield-dependency open until the response finishes, which for SSE means one
    # Postgres connection pinned per open stream. Enough concurrent sellers and
    # the pool is fully held by streams waiting on jobs that can no longer get a
    # connection to run.
    async with session_scope() as session:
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


def _last_event_id(request: Request) -> int:
    raw = (
        request.headers.get("last-event-id")
        or request.headers.get("x-solai-last-event-id")
        or request.query_params.get("lastEventId")
        or "0"
    )
    try:
        return max(0, int(raw))
    except ValueError:
        return 0


@router.get("/jobs/{job_id}/events")
async def resume_generation_stream(
    job_id: str,
    request: Request,
    token: DraftToken,
    settings: AppSettings,
) -> StreamingResponse:
    """Reattach to a running job instead of starting a second one.

    Called when the seller's connection dropped or the tab was backgrounded;
    `Last-Event-ID` (or `?lastEventId=`) makes the replay resume rather than
    repeat.
    """
    async with session_scope() as session:
        job = await session.get(GenerationJobRow, job_id)
        if job is None:
            raise NotFoundError("Generation job not found")
        await _require_draft(session, job.draft_id, token)

    return StreamingResponse(
        _sse_stream(request, settings, job_id, last_event_id=_last_event_id(request)),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
            "X-Solai-Generation-Job-Id": job_id,
        },
    )


async def _sse_stream(
    request: Request,
    settings: Settings,
    job_id: str,
    *,
    last_event_id: int = 0,
) -> AsyncIterator[str]:
    """Stream a job's events from `last_event_id` onward.

    The Redis event log is authoritative and pub/sub is only a wakeup, so an
    event emitted before this response subscribed is still delivered, and a
    reconnect can resume mid-generation instead of restarting the job.
    """
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    pubsub = redis.pubsub()
    await pubsub.subscribe(generation_channel(job_id))
    cursor = max(0, last_event_id)
    idle_seconds = 0.0
    since_terminal_check = _TERMINAL_CHECK_SECONDS
    try:
        while True:
            events = await read_generation_events(redis, job_id, after_index=cursor)
            for index, payload in events:
                cursor = index
                event_type = str(payload.get("type", "message"))
                yield _sse(event_type, payload, event_id=index)
                if event_type == "result":
                    return

            if events:
                idle_seconds = 0.0
            else:
                # A job can die before emitting anything (killed process, lost
                # worker), leaving a log that stays empty forever. The row is the
                # fallback so the client still gets a terminal event — but
                # reading it costs a database round trip, and one per stream per
                # second is enough to exhaust the pool during a generation
                # burst, so only look on the slow cadence.
                if since_terminal_check >= _TERMINAL_CHECK_SECONDS:
                    since_terminal_check = 0.0
                    terminal = await _terminal_result(job_id)
                    if terminal is not None:
                        yield _sse(
                            "result", {"type": "result", "result": terminal}, event_id=cursor + 1
                        )
                        return
                if idle_seconds >= settings.generation_stream_idle_timeout_seconds:
                    yield _sse(
                        "result",
                        {
                            "type": "result",
                            "result": {
                                "outcome": "error",
                                "message": "Generation timed out.",
                                "chargedAllowance": False,
                            },
                        },
                        event_id=cursor + 1,
                    )
                    return

            message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
            if message is None:
                idle_seconds += 1.0
                since_terminal_check += 1.0
                yield ": keepalive\n\n"
    finally:
        await pubsub.unsubscribe(generation_channel(job_id))
        await pubsub.aclose()
        await redis.aclose()


async def _terminal_result(job_id: str) -> dict[str, Any] | None:
    factory = get_session_factory()
    async with factory() as session:
        job = await session.get(GenerationJobRow, job_id)
        if job is None:
            return {
                "outcome": "error",
                "message": "Generation job not found.",
                "chargedAllowance": False,
            }
        if job.result_payload:
            return dict(job.result_payload)
        if job.status == "failed":
            return {
                "outcome": "error",
                "message": job.error_message or "Generation failed.",
                "chargedAllowance": bool(job.charged_allowance),
            }
    return None


def _sse(event: str, payload: dict[str, Any], *, event_id: int | None = None) -> str:
    prefix = f"id: {event_id}\n" if event_id is not None else ""
    return f"{prefix}event: {event}\ndata: {json.dumps(payload)}\n\n"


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
    token: DraftToken,
    settings: AppSettings,
    arq_pool: ArqPool,
) -> StreamingResponse:
    # Same connection-lifetime reasoning as /analyse above.
    async with session_scope() as session:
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
