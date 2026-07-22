from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import BackgroundTasks, Request

from app.core.exceptions import ValidationAppError
from app.core.security import (
    generate_opaque_token,
    hash_password,
    hash_token,
    validate_password_strength,
)
from app.models.audit import AuditTone
from app.models.session import RevokedReason
from app.models.verification import PasswordResetToken
from app.services.base import ServiceBase


class PasswordResetService(ServiceBase):
    async def forgot_password(
        self, email: str, request: Request, background_tasks: BackgroundTasks
    ) -> None:
        ip = request.client.host if request.client else "unknown"
        await self.rate_limiter.cooldown(f"forgot:email:{email.lower()}", 60)
        await self.rate_limiter.enforce(
            f"forgot:ip:{ip}", 5, 3600, "Too many password reset requests."
        )

        user = await self.users.get_by_email(email)
        if user is not None:
            token = generate_opaque_token()
            record = PasswordResetToken(
                user_id=user.id,
                token_hash=hash_token(token),
                expires_at=datetime.now(UTC) + timedelta(hours=1),
                requested_ip=ip,
            )
            await self.verification.create_reset_token(record)
            reset_url = f"{self.settings.frontend_url}/reset-password?token={token}"
            await self.notifications.queue_email(
                user.email,
                "Reset your SolAI password",
                f"Use this link to reset your password (expires in 1 hour): {reset_url}",
                background_tasks,
            )
            await self._audit(
                workspace_id=await self._workspace_id_for_user(user.id),
                actor_user_id=user.id,
                action="auth.password.reset_requested",
                tone=AuditTone.info,
                request=request,
            )
            # See base.py::_issue_session for why this is needed — the
            # queued outbox message must be visible to a client that reads
            # it back right after this response (e.g. a reset-link lookup).
            await self.session.commit()
        await self.rate_limiter.set_cooldown(f"forgot:email:{email.lower()}", 60)

    async def reset_password(self, token: str, password: str, request: Request) -> None:
        validate_password_strength(password)
        record = await self.verification.get_reset_token(hash_token(token))
        if (
            record is None
            or record.consumed_at is not None
            or record.expires_at < datetime.now(UTC)
        ):
            raise ValidationAppError("Reset link expired or invalid.", "auth.reset_invalid")

        user = await self.users.get_by_id(record.user_id)
        if user is None:
            raise ValidationAppError("Reset link expired or invalid.", "auth.reset_invalid")

        user.password_hash = hash_password(password)
        user.password_changed_at = datetime.now(UTC)
        record.consumed_at = datetime.now(UTC)
        await self.users.update(user)
        await self.sessions.revoke_all_for_user(user.id, RevokedReason.password_changed)
        await self._audit(
            workspace_id=await self._workspace_id_for_user(user.id),
            actor_user_id=user.id,
            action="auth.password.reset_completed",
            tone=AuditTone.success,
            request=request,
        )
        # See base.py::_issue_session for why this is needed — an immediate
        # login with the new password must not race this write.
        await self.session.commit()
