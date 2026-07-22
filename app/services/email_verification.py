from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import BackgroundTasks, Request

from app.core.exceptions import ValidationAppError
from app.core.security import constant_time_compare, generate_numeric_code, hash_token
from app.models.audit import AuditTone
from app.models.user import User
from app.models.verification import EmailVerificationCode
from app.services.base import ServiceBase


class EmailVerificationService(ServiceBase):
    async def send_email_verification(self, user: User, background_tasks: BackgroundTasks) -> None:
        await self.rate_limiter.cooldown(f"email_verify:send:{user.id}", 60)
        code = generate_numeric_code()
        record = EmailVerificationCode(
            user_id=user.id,
            code_hash=hash_token(code),
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
        )
        await self.verification.create_email_code(record)
        await self.notifications.queue_email(
            user.email,
            "Verify your SolAI email",
            f"Your verification code is {code}. It expires in 15 minutes.",
            background_tasks,
        )
        await self.rate_limiter.set_cooldown(f"email_verify:send:{user.id}", 60)
        # See base.py::_issue_session for why this is needed — the queued
        # outbox message must be visible to a client that reads it back
        # right after this response.
        await self.session.commit()

    async def verify_email(self, user: User, code: str, request: Request) -> None:
        record = await self.verification.get_active_email_code(user.id)
        if record is None:
            raise ValidationAppError("Verification code expired.", "auth.code_expired")
        if record.attempts >= record.max_attempts:
            raise ValidationAppError("Too many attempts.", "auth.code_attempts_exceeded")
        record.attempts += 1
        if not constant_time_compare(hash_token(code), record.code_hash):
            # Commit (not just flush) so the attempt count survives the rollback that
            # get_db_session() performs when this exception propagates — otherwise the
            # attempt-limiting counter never actually persists.
            await self.session.commit()
            raise ValidationAppError("Invalid verification code.", "auth.invalid_code")
        record.consumed_at = datetime.now(UTC)
        user.email_verified_at = datetime.now(UTC)
        await self.users.update(user)
        await self._audit(
            workspace_id=await self._workspace_id_for_user(user.id),
            actor_user_id=user.id,
            action="auth.email.verified",
            tone=AuditTone.success,
            request=request,
        )
