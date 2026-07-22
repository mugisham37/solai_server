from __future__ import annotations

from uuid import UUID

from fastapi import Request

from app.core.exceptions import NotFoundError
from app.models.audit import AuditTone
from app.models.session import RevokedReason
from app.models.user import User
from app.schemas.session import ActiveSessionResponse
from app.services.base import ServiceBase


class SessionService(ServiceBase):
    async def list_sessions(self, user: User, request: Request) -> list[ActiveSessionResponse]:
        current_id = await self._current_session_id(request)
        sessions = await self.sessions.list_for_user(user.id)
        return [
            ActiveSessionResponse(
                id=s.id,
                device_label=s.device_label,
                ip_address=s.ip_address,
                user_agent=s.user_agent,
                created_at=s.created_at,
                last_used_at=s.last_used_at,
                is_current=s.id == current_id,
            )
            for s in sessions
        ]

    async def revoke_session(self, user: User, session_id: UUID, request: Request) -> None:
        token = await self.sessions.get_by_id(session_id)
        if token is None or token.user_id != user.id:
            raise NotFoundError("Session not found.", "auth.session_not_found")
        if token.revoked_at is None:
            await self.sessions.revoke(token, RevokedReason.admin_revoked)
            await self._audit(
                workspace_id=await self._workspace_id_for_user(user.id),
                actor_user_id=user.id,
                action="auth.session.revoked",
                tone=AuditTone.warning,
                request=request,
                metadata={"session_id": str(session_id)},
            )
        # See base.py::_issue_session for why this is needed.
        await self.session.commit()

    async def revoke_other_sessions(self, user: User, request: Request) -> None:
        current_id = await self._current_session_id(request)
        if current_id:
            await self.sessions.revoke_all_except(user.id, current_id, RevokedReason.admin_revoked)
        else:
            await self.sessions.revoke_all_for_user(user.id, RevokedReason.admin_revoked)
        # See base.py::_issue_session for why this is needed.
        await self.session.commit()
