from __future__ import annotations

import asyncio
from uuid import UUID

from fastapi import BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.repositories.outbox import OutboxRepository
from app.services.notifications.service import NotificationService

logger = get_logger(__name__)

OUTBOX_SWEEP_INTERVAL_SECONDS = 30


async def dispatch_outbox_message(session: AsyncSession, message_id: UUID) -> None:
    service = NotificationService(session)
    await service._dispatch(message_id)


def schedule_outbox_dispatch(
    background_tasks: BackgroundTasks,
    session: AsyncSession,
    message_id: UUID,
) -> None:
    background_tasks.add_task(_dispatch_with_session, message_id)


async def _dispatch_with_session(message_id: UUID) -> None:
    from app.db.session import get_session_factory

    factory = get_session_factory()
    async with factory() as session:
        try:
            service = NotificationService(session)
            await service._dispatch(message_id)
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def sweep_outbox() -> int:
    from app.db.session import get_session_factory
    from app.models.outbox import OutboxStatus

    factory = get_session_factory()
    processed = 0
    async with factory() as session:
        repo = OutboxRepository(session)
        service = NotificationService(session)
        messages = await repo.list_retryable()
        for message in messages:
            if message.status == OutboxStatus.failed:
                await repo.mark_pending(message.id)
            try:
                await service._dispatch(message.id)
                processed += 1
                logger.info(
                    "outbox_message_dispatched",
                    message_id=str(message.id),
                    attempts=message.attempts + 1,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "outbox_dispatch_failed",
                    message_id=str(message.id),
                    error=str(exc),
                )
        await session.commit()
    return processed


async def outbox_sweep_loop(stop_event: asyncio.Event) -> None:
    while not stop_event.is_set():
        try:
            await sweep_outbox()
        except Exception:
            logger.exception("outbox_sweep_failed")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=OUTBOX_SWEEP_INTERVAL_SECONDS)
        except TimeoutError:
            continue
