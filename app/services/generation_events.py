import json
from typing import Any

from redis.asyncio import Redis

from app.schemas.generation import GenerationStreamEvent


def generation_channel(job_id: str) -> str:
    return f"solai:generation:{job_id}"


async def publish_generation_event(
    redis: Redis, job_id: str, event: GenerationStreamEvent | dict[str, Any]
) -> None:
    if hasattr(event, "model_dump"):
        payload = event.model_dump(mode="json")  # type: ignore[union-attr]
    else:
        payload = event
    await redis.publish(generation_channel(job_id), json.dumps(payload))


async def publish_generation_result(redis: Redis, job_id: str, result: dict[str, Any]) -> None:
    await redis.publish(
        generation_channel(job_id),
        json.dumps({"type": "result", "result": result}),
    )
