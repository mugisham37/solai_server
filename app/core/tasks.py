"""Fire-and-forget task spawning that survives the garbage collector.

`asyncio.create_task` only keeps a weak reference to the task, so a task whose
handle nobody stores can be collected while still awaiting — the loop reports
"Task was destroyed but it is pending" and, worse for us, whatever it was doing
half-finishes: a generation job that dies here leaves its asyncpg connection
mid-query (later surfacing as "another operation is in progress") and its SSE
stream waiting for events that will never arrive.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any

from app.core.logging import get_logger

logger = get_logger(__name__)

_background_tasks: set[asyncio.Task[Any]] = set()


def spawn_background_task(coro: Coroutine[Any, Any, Any], *, name: str) -> asyncio.Task[Any]:
    task = asyncio.create_task(coro, name=name)
    _background_tasks.add(task)
    task.add_done_callback(_on_done)
    return task


def _on_done(task: asyncio.Task[Any]) -> None:
    _background_tasks.discard(task)
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.error("background_task_failed", task=task.get_name(), error=str(exc), exc_info=exc)


def pending_background_tasks() -> int:
    return len(_background_tasks)


async def drain_background_tasks(timeout: float = 5.0) -> None:
    """Give in-flight inline jobs a chance to finish on shutdown."""
    if not _background_tasks:
        return
    await asyncio.wait(set(_background_tasks), timeout=timeout)


__all__ = ["drain_background_tasks", "pending_background_tasks", "spawn_background_task"]
