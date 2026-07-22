from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.verification import EmailVerificationCode, PasswordResetToken


class VerificationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_email_code(self, code: EmailVerificationCode) -> EmailVerificationCode:
        await self.session.execute(
            update(EmailVerificationCode)
            .where(
                EmailVerificationCode.user_id == code.user_id,
                EmailVerificationCode.consumed_at.is_(None),
            )
            .values(consumed_at=datetime.now(UTC))
        )
        self.session.add(code)
        await self.session.flush()
        return code

    async def get_active_email_code(self, user_id: UUID) -> EmailVerificationCode | None:
        stmt = (
            select(EmailVerificationCode)
            .where(
                EmailVerificationCode.user_id == user_id,
                EmailVerificationCode.consumed_at.is_(None),
                EmailVerificationCode.expires_at > datetime.now(UTC),
            )
            .order_by(EmailVerificationCode.created_at.desc())
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def create_reset_token(self, token: PasswordResetToken) -> PasswordResetToken:
        self.session.add(token)
        await self.session.flush()
        return token

    async def get_reset_token(self, token_hash: str) -> PasswordResetToken | None:
        stmt = select(PasswordResetToken).where(PasswordResetToken.token_hash == token_hash)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()
