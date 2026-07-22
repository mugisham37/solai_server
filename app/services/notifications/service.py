from __future__ import annotations

from uuid import UUID

from fastapi import BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.models.outbox import OutboxChannel, OutboxMessage, OutboxStatus
from app.repositories.outbox import OutboxRepository
from app.services.notifications.email import EmailMessage, build_email_provider
from app.services.notifications.sms import SMSMessage, build_sms_provider


class NotificationService:
    def __init__(self, session: AsyncSession, settings: Settings | None = None) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.outbox = OutboxRepository(session)
        self.email_provider = build_email_provider(self.settings.email_provider, self.settings)
        self.sms_provider = build_sms_provider(self.settings.sms_provider, self.settings)

    async def queue_email(
        self,
        to: str,
        subject: str,
        body: str,
        background_tasks: BackgroundTasks | None = None,
    ) -> UUID:
        message = await self.outbox.create(
            OutboxMessage(
                channel=OutboxChannel.email,
                payload={"to": to, "subject": subject, "body": body},
                status=OutboxStatus.pending,
            )
        )
        if background_tasks is not None:
            background_tasks.add_task(self._dispatch, message.id)
        return message.id

    async def queue_sms(
        self,
        to: str,
        body: str,
        background_tasks: BackgroundTasks | None = None,
    ) -> UUID:
        message = await self.outbox.create(
            OutboxMessage(
                channel=OutboxChannel.sms,
                payload={"to": to, "body": body},
                status=OutboxStatus.pending,
            )
        )
        if background_tasks is not None:
            background_tasks.add_task(self._dispatch, message.id)
        return message.id

    async def _dispatch(self, message_id: UUID) -> None:
        message = await self.outbox.get(message_id)
        if message is None or message.status != OutboxStatus.pending:
            return
        try:
            if message.channel == OutboxChannel.email:
                await self.email_provider.send(
                    EmailMessage(
                        to=message.payload["to"],
                        subject=message.payload["subject"],
                        body=message.payload["body"],
                    )
                )
            else:
                await self.sms_provider.send(
                    SMSMessage(to=message.payload["to"], body=message.payload["body"])
                )
            await self.outbox.mark_sent(message_id)
        except Exception as exc:  # noqa: BLE001
            await self.outbox.mark_failed(message_id, str(exc))
