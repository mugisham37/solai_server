from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

import httpx

from app.core.config import Settings
from app.core.logging import get_logger

logger = get_logger(__name__)


@dataclass
class SMSMessage:
    to: str
    body: str


class SMSProvider(ABC):
    @abstractmethod
    async def send(self, message: SMSMessage) -> None: ...


class ConsoleSMSProvider(SMSProvider):
    async def send(self, message: SMSMessage) -> None:
        logger.info("console_sms_sent", to=message.to, body=message.body)


class AfricasTalkingSMSProvider(SMSProvider):
    def __init__(self, api_key: str, username: str, sender_id: str) -> None:
        self._api_key = api_key
        self._username = username
        self._sender_id = sender_id

    async def send(self, message: SMSMessage) -> None:
        async with httpx.AsyncClient() as client:
            response = await client.post(
                "https://api.africastalking.com/version1/messaging",
                headers={"apiKey": self._api_key, "Accept": "application/json"},
                data={
                    "username": self._username,
                    "to": message.to,
                    "message": message.body,
                    "from": self._sender_id,
                },
            )
            response.raise_for_status()


def build_sms_provider(provider: str, settings: Settings) -> SMSProvider:
    if provider == "africas_talking":
        return AfricasTalkingSMSProvider(
            settings.africas_talking_api_key,
            settings.africas_talking_username,
            settings.africas_talking_sender_id,
        )
    return ConsoleSMSProvider()
