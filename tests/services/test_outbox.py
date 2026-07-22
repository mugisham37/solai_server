from __future__ import annotations

from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.outbox import OutboxChannel, OutboxMessage, OutboxStatus
from app.repositories.outbox import OUTBOX_MAX_ATTEMPTS, OutboxRepository
from app.tasks.outbox import sweep_outbox


@pytest.mark.asyncio
async def test_list_retryable_includes_failed_under_max_attempts(db_session: AsyncSession) -> None:
    repo = OutboxRepository(db_session)
    message = OutboxMessage(
        id=uuid4(),
        channel=OutboxChannel.email,
        payload={"to": "a@example.com", "subject": "Hi", "body": "Hello"},
        status=OutboxStatus.failed,
        attempts=2,
    )
    await repo.create(message)

    retryable = await repo.list_retryable()
    assert len(retryable) == 1
    assert retryable[0].id == message.id


@pytest.mark.asyncio
async def test_list_retryable_excludes_failed_at_max_attempts(db_session: AsyncSession) -> None:
    repo = OutboxRepository(db_session)
    message = OutboxMessage(
        id=uuid4(),
        channel=OutboxChannel.email,
        payload={"to": "a@example.com", "subject": "Hi", "body": "Hello"},
        status=OutboxStatus.failed,
        attempts=OUTBOX_MAX_ATTEMPTS,
    )
    await repo.create(message)

    retryable = await repo.list_retryable()
    assert retryable == []


@pytest.mark.asyncio
async def test_sweep_outbox_retries_failed_message(
    db_session: AsyncSession, session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.db.session.get_session_factory", lambda: session_factory)
    repo = OutboxRepository(db_session)
    message = OutboxMessage(
        id=uuid4(),
        channel=OutboxChannel.email,
        payload={"to": "a@example.com", "subject": "Hi", "body": "Hello"},
        status=OutboxStatus.failed,
        attempts=1,
    )
    await repo.create(message)
    await db_session.commit()

    with patch(
        "app.services.notifications.service.NotificationService._dispatch",
        new=AsyncMock(),
    ) as dispatch:
        processed = await sweep_outbox()
        assert processed == 1
        dispatch.assert_awaited_once_with(message.id)
