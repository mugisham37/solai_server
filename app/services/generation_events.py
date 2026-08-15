"""Generation event transport.

Every event is appended to a Redis list *and* published on a pub/sub channel.
The list is the source of truth: pub/sub only wakes a listener up. Relying on
pub/sub alone loses any event emitted before the SSE response subscribed — with
fake providers a whole generation can finish in that window, leaving the seller
watching a spinner that never resolves. The list index doubles as the SSE
`id:`, which is what lets a reconnecting client resume mid-generation.
"""

import json
from typing import Any

from redis.asyncio import Redis

from app.schemas.generation import GenerationStreamEvent


def generation_channel(job_id: str) -> str:
    return f"solai:generation:{job_id}"


def generation_log_key(job_id: str) -> str:
    return f"solai:generation:{job_id}:log"


async def _append_and_publish(
    redis: Redis, job_id: str, payload: dict[str, Any], *, ttl_seconds: int
) -> int:
    raw = json.dumps(payload)
    key = generation_log_key(job_id)
    pipe = redis.pipeline()
    pipe.rpush(key, raw)
    pipe.expire(key, ttl_seconds)
    pipe.publish(generation_channel(job_id), raw)
    results = await pipe.execute()
    return int(results[0])


async def publish_generation_event(
    redis: Redis,
    job_id: str,
    event: GenerationStreamEvent | dict[str, Any],
    *,
    ttl_seconds: int = 3600,
) -> int:
    if hasattr(event, "model_dump"):
        payload = event.model_dump(mode="json")  # type: ignore[union-attr]
    else:
        payload = event
    return await _append_and_publish(redis, job_id, payload, ttl_seconds=ttl_seconds)


async def publish_generation_result(
    redis: Redis,
    job_id: str,
    result: dict[str, Any],
    *,
    ttl_seconds: int = 3600,
) -> int:
    return await _append_and_publish(
        redis,
        job_id,
        {"type": "result", "result": result},
        ttl_seconds=ttl_seconds,
    )


async def read_generation_events(
    redis: Redis, job_id: str, *, after_index: int
) -> list[tuple[int, dict[str, Any]]]:
    """Events with a 1-based index greater than `after_index`."""
    raw_events = await redis.lrange(generation_log_key(job_id), after_index, -1)
    out: list[tuple[int, dict[str, Any]]] = []
    for offset, raw in enumerate(raw_events):
        try:
            out.append((after_index + offset + 1, json.loads(raw)))
        except json.JSONDecodeError:
            continue
    return out
