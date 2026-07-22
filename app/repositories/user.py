from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User, UserStatus


class UserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, user_id: UUID) -> User | None:
        return await self.session.get(User, user_id)

    async def get_by_email(self, email: str) -> User | None:
        stmt = select(User).where(func.lower(User.email) == email.lower())
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def create(self, user: User) -> User:
        self.session.add(user)
        await self.session.flush()
        return user

    async def update(self, user: User) -> User:
        await self.session.flush()
        return user

    async def set_lockout_until(self, user_id: UUID, until: datetime | None) -> None:
        await self.session.execute(
            update(User)
            .where(User.id == user_id)
            .values(lockout_until=until, updated_at=datetime.now(UTC))
        )

    async def email_exists(self, email: str) -> bool:
        stmt = select(func.count()).select_from(User).where(func.lower(User.email) == email.lower())
        result = await self.session.execute(stmt)
        return int(result.scalar_one()) > 0

    async def disable_if_active(self, user_id: UUID) -> None:
        await self.session.execute(
            update(User)
            .where(User.id == user_id)
            .values(status=UserStatus.disabled, updated_at=datetime.now(UTC))
        )
