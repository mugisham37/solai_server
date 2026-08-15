"""Job implementations shared by the inline dev path and the Arq worker.

Both execution modes call the exact same *_job functions below — the only
difference is who calls them: app/api/routes/generation.py's
asyncio.create_task(...) when settings.generation_inline is True (default,
for local/dev), or the Arq worker (app/workers/settings.py) when it's
False. This is what makes generation/publish durable — a real Arq job
survives an API process restart or the seller backgrounding the tab, which
an in-process asyncio.create_task cannot.
"""

from __future__ import annotations

from typing import Any

from redis.asyncio import Redis

from app.ai.registry import get_providers
from app.core.db import get_session_factory
from app.core.settings import get_settings
from app.models.generation import GenerationJobRow
from app.schemas.generation import AnalyseAndBuildInput, RegenerateScenesInput
from app.services.generation import GenerationOrchestrator
from app.services.generation_events import publish_generation_event, publish_generation_result
from app.services.publish import run_publish_job as _run_publish_job_impl


async def run_generation_analyse_job(job_id: str, subject_key: str) -> None:
    settings = get_settings()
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
                await publish_generation_event(
                    redis, job_id, event, ttl_seconds=settings.generation_event_log_ttl_seconds
                )

            orch = GenerationOrchestrator(session, get_providers(), settings, publish=sink)
            input_data = AnalyseAndBuildInput.model_validate(job.input_payload)
            result = await orch.analyse_and_build(
                job=job, input_data=input_data, subject_key=subject_key
            )
            await session.commit()
            await publish_generation_result(
                redis,
                job_id,
                result.model_dump(mode="json"),
                ttl_seconds=settings.generation_event_log_ttl_seconds,
            )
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
                await publish_generation_result(
                    redis,
                    job_id,
                    job.result_payload,
                    ttl_seconds=settings.generation_event_log_ttl_seconds,
                )
    finally:
        await redis.aclose()


async def run_generation_scenes_job(
    job_id: str, subject_key: str, body: RegenerateScenesInput
) -> None:
    settings = get_settings()
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    factory = get_session_factory()
    try:
        async with factory() as sess:
            job = await sess.get(GenerationJobRow, job_id)
            if job is None:
                return
            job.status = "running"

            async def sink(event: Any) -> None:
                await publish_generation_event(
                    redis, job_id, event, ttl_seconds=settings.generation_event_log_ttl_seconds
                )

            orch = GenerationOrchestrator(sess, get_providers(), settings, publish=sink)
            result = await orch.regenerate_scenes(
                input_data=body, subject_key=subject_key, job_id=job_id
            )
            job.status = "succeeded"
            job.charged_allowance = True
            job.result_payload = result
            await sess.commit()
            await publish_generation_result(
                redis,
                job_id,
                result,
                ttl_seconds=settings.generation_event_log_ttl_seconds,
            )
    except Exception as exc:  # noqa: BLE001
        async with factory() as sess:
            job = await sess.get(GenerationJobRow, job_id)
            if job is not None:
                job.status = "failed"
                job.error_message = str(exc)
                await sess.commit()
    finally:
        await redis.aclose()


async def run_publish_job(job_id: str) -> None:
    await _run_publish_job_impl(job_id)


# --- Arq wrappers: Arq calls every job function with `ctx` as the first
# positional argument (worker-level context dict), which the inline callers
# above don't have/need.


async def arq_run_generation_analyse_job(ctx: dict, job_id: str, subject_key: str) -> None:
    await run_generation_analyse_job(job_id, subject_key)


async def arq_run_generation_scenes_job(
    ctx: dict, job_id: str, subject_key: str, body_json: dict
) -> None:
    await run_generation_scenes_job(
        job_id, subject_key, RegenerateScenesInput.model_validate(body_json)
    )


async def arq_run_publish_job(ctx: dict, job_id: str) -> None:
    await run_publish_job(job_id)


__all__ = [
    "arq_run_generation_analyse_job",
    "arq_run_generation_scenes_job",
    "arq_run_publish_job",
    "run_generation_analyse_job",
    "run_generation_scenes_job",
    "run_publish_job",
]
