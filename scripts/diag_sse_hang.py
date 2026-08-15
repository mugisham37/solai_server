"""Diagnostic: reproduce the concurrent-SSE hang and dump awaiting coroutines.

Not part of the test suite. Mirrors tests/integration/test_generation_load.py,
but instead of hanging forever it prints every pending asyncio task's stack once
the deadline passes, which is what identifies the stuck await.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import traceback

os.environ.setdefault("APP_SECRET_KEY", "test-secret-key-16-chars")
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://solai:solai@localhost:5433/solai")
os.environ.setdefault("REDIS_URL", "redis://localhost:6380/13")
os.environ.setdefault("GENERATION_INLINE", "true")
os.environ.setdefault("S3_ENDPOINT_URL", "http://localhost:9000")
os.environ.setdefault("S3_ACCESS_KEY_ID", "solai")
os.environ.setdefault("S3_SECRET_ACCESS_KEY", "solai_secret")
os.environ.setdefault("S3_BUCKET", "solai-drafts")
os.environ.setdefault("S3_PUBLIC_BASE_URL", "http://localhost:9000/solai-drafts")

from httpx import ASGITransport, AsyncClient  # noqa: E402

from app.core.db import dispose_db, init_db  # noqa: E402
from app.core.settings import get_settings  # noqa: E402

get_settings.cache_clear()

from app.main import create_app  # noqa: E402

CONCURRENT = int(os.environ.get("DIAG_CONCURRENT", "15"))
DEADLINE = float(os.environ.get("DIAG_DEADLINE", "25"))


async def one(client: AsyncClient, index: int) -> str:
    create = await client.post("/v1/draft")
    draft_id = create.json()["draftId"]
    token = create.headers["X-Solai-Draft-Token"]
    events: list[str] = []
    async with client.stream(
        "POST",
        "/v1/generation/analyse",
        headers={"X-Solai-Draft-Token": token},
        json={
            "draftId": draft_id,
            "imageUrls": [f"https://example.com/photo-{index}.webp"],
            "hint": f"item number {index}",
        },
        timeout=None,
    ) as response:
        event_name = "message"
        async for line in response.aiter_lines():
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                payload = json.loads(line[5:].strip())
                events.append(event_name)
                if event_name == "result" or payload.get("type") == "result":
                    return f"#{index} ok after {len(events)} events"
            elif line.startswith(":"):
                events.append("keepalive")
    return f"#{index} stream ended with NO result, events={events}"


async def main() -> int:
    settings = get_settings()
    init_db(settings)
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        tasks = [asyncio.create_task(one(client, i), name=f"gen-{i}") for i in range(CONCURRENT)]
        done, pending = await asyncio.wait(tasks, timeout=DEADLINE)
        for task in done:
            try:
                print(task.result())
            except Exception as exc:  # noqa: BLE001
                print(f"{task.get_name()} raised {type(exc).__name__}: {exc}")

        if not pending:
            print(f"ALL {CONCURRENT} COMPLETED — no hang this run")
            await dispose_db()
            return 0

        print(f"\n=== HUNG: {len(pending)}/{CONCURRENT} stuck after {DEADLINE}s ===")
        for task in asyncio.all_tasks():
            if task is asyncio.current_task():
                continue
            print(f"\n--- task {task.get_name()} | {task.get_coro()} ---")
            stack = task.get_stack(limit=25)
            if not stack:
                print("   (no python frames: awaiting a bare Future)")
            for frame in stack:
                print(
                    f"   {frame.f_code.co_filename}:{frame.f_lineno} in {frame.f_code.co_name}"
                )
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        await dispose_db()
        return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
