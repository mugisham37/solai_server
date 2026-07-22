from __future__ import annotations

from datetime import UTC, datetime, timedelta

from redis.asyncio import Redis

from app.core.exceptions import RateLimitError
from app.db.session import get_redis


class RateLimiter:
    def __init__(self, redis: Redis[str] | None = None) -> None:
        self._redis = redis

    @property
    def redis(self) -> Redis[str]:
        if self._redis is None:
            return get_redis()
        return self._redis

    async def hit(self, key: str, limit: int, window_seconds: int) -> int:
        count = await self.redis.incr(key)
        if count == 1:
            await self.redis.expire(key, window_seconds)
        return int(count)

    async def enforce(self, key: str, limit: int, window_seconds: int, detail: str) -> None:
        count = await self.hit(key, limit, window_seconds)
        if count > limit:
            ttl = await self.redis.ttl(key)
            retry_after = max(ttl, 1)
            raise RateLimitError(detail=detail, retry_after=retry_after)

    async def cooldown(self, key: str, seconds: int) -> None:
        existing = await self.redis.get(key)
        if existing:
            ttl = await self.redis.ttl(key)
            raise RateLimitError(
                detail="Please wait before trying again.",
                retry_after=max(ttl, 1),
            )
        await self.redis.setex(key, seconds, "1")

    async def set_cooldown(self, key: str, seconds: int) -> None:
        await self.redis.setex(key, seconds, "1")


LOCKOUT_ESCALATION = [60, 300, 900]


class LoginLockoutManager:
    def __init__(self, redis: Redis[str] | None = None) -> None:
        self._redis = redis

    @property
    def redis(self) -> Redis[str]:
        if self._redis is None:
            return get_redis()
        return self._redis

    async def record_failure(self, account_key: str) -> timedelta | None:
        count_key = f"login_fail:{account_key}"
        count = await self.redis.incr(count_key)
        if count == 1:
            await self.redis.expire(count_key, 900)
        if count >= 5:
            level_key = f"login_lockout_level:{account_key}"
            level = await self.redis.incr(level_key)
            await self.redis.expire(level_key, 86400)
            idx = min(int(level) - 1, len(LOCKOUT_ESCALATION) - 1)
            duration = LOCKOUT_ESCALATION[idx]
            lockout_until = datetime.now(UTC) + timedelta(seconds=duration)
            await self.redis.setex(
                f"login_locked:{account_key}", duration, lockout_until.isoformat()
            )
            return timedelta(seconds=duration)
        return None

    async def clear_failures(self, account_key: str) -> None:
        await self.redis.delete(f"login_fail:{account_key}", f"login_locked:{account_key}")

    async def is_locked(
        self, account_key: str, persisted_lockout_until: datetime | None
    ) -> int | None:
        locked = await self.redis.get(f"login_locked:{account_key}")
        if locked:
            ttl = await self.redis.ttl(f"login_locked:{account_key}")
            return max(ttl, 1)
        if persisted_lockout_until and persisted_lockout_until > datetime.now(UTC):
            return int((persisted_lockout_until - datetime.now(UTC)).total_seconds())
        return None
