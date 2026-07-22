from __future__ import annotations

from datetime import UTC, datetime

from fastapi import Request, Response

from app.core.exceptions import AuthenticationError
from app.core.security import hash_password, validate_password_strength, verify_password
from app.models.audit import AuditTone
from app.models.session import RevokedReason
from app.models.user import User
from app.services.base import ServiceBase


class PasswordService(ServiceBase):
    async def change_password(
        self,
        user: User,
        current_password: str,
        new_password: str,
        request: Request,
        response: Response,
    ) -> None:
        if not user.password_hash or not verify_password(user.password_hash, current_password):
            raise AuthenticationError("Current password is incorrect.", "auth.invalid_password")
        validate_password_strength(new_password)
        user.password_hash = hash_password(new_password)
        user.password_changed_at = datetime.now(UTC)
        await self.users.update(user)

        current_session_id = await self._current_session_id(request)
        if current_session_id:
            await self.sessions.revoke_all_except(
                user.id, current_session_id, RevokedReason.password_changed
            )
        else:
            await self.sessions.revoke_all_for_user(user.id, RevokedReason.password_changed)

        await self._audit(
            workspace_id=await self._workspace_id_for_user(user.id),
            actor_user_id=user.id,
            action="auth.password.changed",
            tone=AuditTone.warning,
            request=request,
        )
        # See app/services/base.py::_issue_session for why this is needed —
        # an immediate re-login with the new password must not race the
        # write.
        await self.session.commit()
