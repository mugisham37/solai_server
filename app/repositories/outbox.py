from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.outbox import OutboxMessage, OutboxStatus

OUTBOX_MAX_ATTEMPTS = 5


class OutboxRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, message: OutboxMessage) -> OutboxMessage:
        self.session.add(message)
        await self.session.flush()
        return message

    async def get(self, message_id: UUID) -> OutboxMessage | None:
        return await self.session.get(OutboxMessage, message_id)

    async def mark_sent(self, message_id: UUID) -> None:
        await self.session.execute(
            update(OutboxMessage)
            .where(OutboxMessage.id == message_id)
            .values(status=OutboxStatus.sent, sent_at=datetime.now(UTC))
        )

    async def mark_failed(self, message_id: UUID, error: str) -> None:
        message = await self.get(message_id)
        if message is None:
            return
        message.status = OutboxStatus.failed
        message.failed_at = datetime.now(UTC)
        message.last_error = error[:1024]
        message.attempts += 1
        await self.session.flush()

    async def list_pending(self, limit: int = 50) -> list[OutboxMessage]:
        stmt = (
            select(OutboxMessage)
            .where(OutboxMessage.status == OutboxStatus.pending)
            .order_by(OutboxMessage.created_at.asc())
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def list_retryable(
        self, limit: int = 50, max_attempts: int = OUTBOX_MAX_ATTEMPTS
    ) -> list[OutboxMessage]:
        stmt = (
            select(OutboxMessage)
            .where(
                or_(
                    OutboxMessage.status == OutboxStatus.pending,
                    and_(
                        OutboxMessage.status == OutboxStatus.failed,
                        OutboxMessage.attempts < max_attempts,
                    ),
                )
            )
            .order_by(OutboxMessage.created_at.asc())
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def mark_pending(self, message_id: UUID) -> None:
        await self.session.execute(
            update(OutboxMessage)
            .where(OutboxMessage.id == message_id)
            .values(status=OutboxStatus.pending, failed_at=None)
        )
