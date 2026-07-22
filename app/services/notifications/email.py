from abc import ABC, abstractmethod
from dataclasses import dataclass

from app.core.config import Settings
from app.core.logging import get_logger

logger = get_logger(__name__)


@dataclass
class EmailMessage:
    to: str
    subject: str
    body: str


class EmailProvider(ABC):
    @abstractmethod
    async def send(self, message: EmailMessage) -> None: ...


class ConsoleEmailProvider(EmailProvider):
    async def send(self, message: EmailMessage) -> None:
        logger.info(
            "console_email_sent",
            to=message.to,
            subject=message.subject,
            body=message.body,
        )


class SmtpEmailProvider(EmailProvider):
    def __init__(self, host: str, port: int, from_email: str, from_name: str) -> None:
        self._host = host
        self._port = port
        self._from_email = from_email
        self._from_name = from_name

    async def send(self, message: EmailMessage) -> None:
        from email.message import EmailMessage as MimeEmail

        import aiosmtplib

        mime = MimeEmail()
        mime["From"] = f"{self._from_name} <{self._from_email}>"
        mime["To"] = message.to
        mime["Subject"] = message.subject
        mime.set_content(message.body)
        await aiosmtplib.send(mime, hostname=self._host, port=self._port)


class ResendEmailProvider(EmailProvider):
    def __init__(self, api_key: str, from_email: str, from_name: str) -> None:
        self._api_key = api_key
        self._from_email = from_email
        self._from_name = from_name

    async def send(self, message: EmailMessage) -> None:
        import httpx

        async with httpx.AsyncClient() as client:
            response = await client.post(
                "https://api.resend.com/emails",
                headers={"Authorization": f"Bearer {self._api_key}"},
                json={
                    "from": f"{self._from_name} <{self._from_email}>",
                    "to": [message.to],
                    "subject": message.subject,
                    "text": message.body,
                },
            )
            response.raise_for_status()


def build_email_provider(provider: str, settings: Settings) -> EmailProvider:
    if provider == "smtp":
        return SmtpEmailProvider(
            settings.smtp_host,
            settings.smtp_port,
            settings.smtp_from_email,
            settings.smtp_from_name,
        )
    if provider == "resend":
        if not settings.resend_api_key:
            raise RuntimeError("RESEND_API_KEY is required for resend provider")
        return ResendEmailProvider(
            settings.resend_api_key,
            settings.smtp_from_email,
            settings.smtp_from_name,
        )
    return ConsoleEmailProvider()
