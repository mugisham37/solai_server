"""Shared Arq connection pool for enqueueing jobs from the API process.

Created lazily on first use and stored on app.state (see app/main.py's
lifespan) so it's created once per process and closed cleanly on shutdown,
mirroring how app.state.redis is already managed.
"""

from __future__ import annotations

from arq import ArqRedis, create_pool
from arq.connections import RedisSettings

from app.core.settings import Settings


async def create_arq_pool(settings: Settings) -> ArqRedis:
    return await create_pool(RedisSettings.from_dsn(settings.redis_url))


__all__ = ["create_arq_pool"]
