#!/usr/bin/env python3
"""Lightweight load smoke for SSE generation + payment webhooks.

Usage (API already running on :8000):
  uv run python scripts/load_sse_webhook.py --base http://127.0.0.1:8000 --concurrency 8 --requests 24
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time

import httpx

from app.payments.provider import get_payment_provider


async def hit_webhook(client: httpx.AsyncClient, base: str) -> float:
    provider = get_payment_provider()
    body = json.dumps(
        {"kind": "collection.succeeded", "providerRef": f"load_{time.time_ns()}"}
    ).encode()
    sig = provider.sign_webhook(body)
    t0 = time.perf_counter()
    res = await client.post(
        f"{base}/v1/webhooks/payments",
        content=body,
        headers={"Content-Type": "application/json", "X-Solai-Signature": sig},
    )
    elapsed = time.perf_counter() - t0
    if res.status_code != 200:
        raise RuntimeError(f"webhook {res.status_code}: {res.text}")
    return elapsed


async def hit_generation_sse(client: httpx.AsyncClient, base: str, draft_id: str, token: str) -> float:
    t0 = time.perf_counter()
    async with client.stream(
        "POST",
        f"{base}/v1/generation/analyse",
        headers={"X-Solai-Draft-Token": token, "Accept": "text/event-stream"},
        json={
            "draftId": draft_id,
            "imageUrls": ["https://example.com/load.webp"],
            "descriptionOnly": True,
        },
        timeout=60.0,
    ) as res:
        if res.status_code != 200:
            body = await res.aread()
            raise RuntimeError(f"sse {res.status_code}: {body[:200]!r}")
        async for _ in res.aiter_lines():
            pass
    return time.perf_counter() - t0


async def ensure_draft(client: httpx.AsyncClient, base: str) -> tuple[str, str]:
    res = await client.post(f"{base}/v1/draft")
    res.raise_for_status()
    draft_id = res.json()["draftId"]
    token = res.headers.get("X-Solai-Draft-Token", "")
    if not token:
        raise RuntimeError("missing draft token")
    return draft_id, token


async def run(base: str, concurrency: int, requests: int, include_sse: bool) -> None:
    sem = asyncio.Semaphore(concurrency)
    webhook_lat: list[float] = []
    sse_lat: list[float] = []

    async with httpx.AsyncClient() as client:
        draft_id, token = await ensure_draft(client, base)

        async def one(i: int) -> None:
            async with sem:
                webhook_lat.append(await hit_webhook(client, base))
                if include_sse and i % 2 == 0:
                    sse_lat.append(await hit_generation_sse(client, base, draft_id, token))

        await asyncio.gather(*(one(i) for i in range(requests)))

    def summarize(name: str, samples: list[float]) -> None:
        if not samples:
            print(f"{name}: skipped")
            return
        print(
            f"{name}: n={len(samples)} "
            f"p50={statistics.median(samples)*1000:.1f}ms "
            f"mean={statistics.mean(samples)*1000:.1f}ms "
            f"max={max(samples)*1000:.1f}ms"
        )

    summarize("webhook", webhook_lat)
    summarize("sse", sse_lat)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--requests", type=int, default=24)
    parser.add_argument("--sse", action="store_true", help="Also load the generation SSE path")
    args = parser.parse_args()
    asyncio.run(run(args.base, args.concurrency, args.requests, args.sse))


if __name__ == "__main__":
    main()
