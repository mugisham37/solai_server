"""Same concurrency check as diag_sse_hang.py, but over real HTTP.

Distinguishes a product bug from an httpx ASGITransport artifact: this one talks
to a running uvicorn instead of driving the app in-process.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time

import httpx

BASE = os.environ.get("DIAG_BASE", "http://127.0.0.1:8000")
CONCURRENT = int(os.environ.get("DIAG_CONCURRENT", "15"))
DEADLINE = float(os.environ.get("DIAG_DEADLINE", "30"))


async def one(client: httpx.AsyncClient, index: int) -> str:
    started = time.perf_counter()
    create = await client.post(f"{BASE}/v1/draft")
    draft_id = create.json()["draftId"]
    token = create.headers["X-Solai-Draft-Token"]
    seen = 0
    async with client.stream(
        "POST",
        f"{BASE}/v1/generation/analyse",
        headers={"X-Solai-Draft-Token": token},
        json={
            "draftId": draft_id,
            "imageUrls": [f"https://example.com/photo-{index}.webp"],
            "hint": f"item number {index}",
        },
        timeout=None,
    ) as response:
        if response.status_code != 200:
            return f"#{index} HTTP {response.status_code}"
        event_name = "message"
        async for line in response.aiter_lines():
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                payload = json.loads(line[5:].strip())
                seen += 1
                if event_name == "result" or payload.get("type") == "result":
                    outcome = (payload.get("result") or payload).get("outcome")
                    ms = (time.perf_counter() - started) * 1000
                    return f"#{index} {outcome} in {ms:.0f}ms ({seen} events)"
    return f"#{index} stream ended with NO result after {seen} events"


async def main() -> int:
    async with httpx.AsyncClient(timeout=None) as client:
        tasks = [asyncio.create_task(one(client, i), name=f"gen-{i}") for i in range(CONCURRENT)]
        done, pending = await asyncio.wait(tasks, timeout=DEADLINE)
        for task in sorted(done, key=lambda t: t.get_name()):
            try:
                print(task.result())
            except Exception as exc:  # noqa: BLE001
                print(f"{task.get_name()} raised {type(exc).__name__}: {exc}")
        if pending:
            print(f"=== HUNG: {len(pending)}/{CONCURRENT} after {DEADLINE}s ===")
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            return 1
        print(f"ALL {CONCURRENT} COMPLETED")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
