from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from fastapi import Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.exceptions import AppError, ValidationAppError
from app.core.rate_limit import LoginLockoutManager, RateLimiter
from app.core.security import create_access_token, generate_opaque_token, hash_token
from app.models.audit import AuditActorType, AuditLog, AuditTone
from app.models.session import RefreshToken
from app.models.user import User
from app.models.workspace import TeamRole, Workspace
from app.repositories.audit import AuditRepository
from app.repositories.session import SessionRepository
from app.repositories.two_factor import TwoFactorRepository
from app.repositories.user import UserRepository
from app.repositories.verification import VerificationRepository
from app.repositories.workspace import WorkspaceRepository
from app.schemas.session import SessionResponse
from app.schemas.user import UserProfileResponse
from app.schemas.workspace import WorkspaceResponse
from app.services.notifications.service import NotificationService

ROLE_ORDER = {
    TeamRole.Viewer: 0,
    TeamRole.Operator: 1,
    TeamRole.Admin: 2,
    TeamRole.Owner: 3,
}


class ServiceBase:
    def __init__(self, session: AsyncSession, settings: Settings | None = None) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.users = UserRepository(session)
        self.sessions = SessionRepository(session)
        self.verification = VerificationRepository(session)
        self.two_factor = TwoFactorRepository(session)
        self.workspaces = WorkspaceRepository(session)
        self.audit = AuditRepository(session)
        self.notifications = NotificationService(session, self.settings)
        self.rate_limiter = RateLimiter()
        self.lockout = LoginLockoutManager()

    async def _issue_session(
        self,
        user: User,
        workspace: Workspace,
        request: Request,
        response: Response,
        family_id: UUID | None = None,
        family_created_at: datetime | None = None,
    ) -> SessionResponse:
        now = datetime.now(UTC)
        family_id = family_id or uuid4()
        family_created_at = family_created_at or now
        absolute_expiry = family_created_at + timedelta(
            days=self.settings.refresh_token_absolute_days
        )
        sliding_expiry = now + timedelta(days=self.settings.refresh_token_sliding_days)
        expires_at = min(absolute_expiry, sliding_expiry)

        raw_refresh = generate_opaque_token()
        refresh = RefreshToken(
            user_id=user.id,
            token_hash=hash_token(raw_refresh),
            family_id=family_id,
            device_label=request.headers.get("User-Agent", "Unknown")[:255],
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("User-Agent"),
            expires_at=expires_at,
            last_used_at=now,
        )
        await self.sessions.create(refresh)

        access_token, access_expires = create_access_token(user.id, user.email, self.settings)
        self._set_refresh_cookie(response, raw_refresh)

        # get_db_session() commits after the response is already sent to the
        # client (FastAPI yield-dependency teardown timing), so without an
        # explicit commit here a client that immediately follows this
        # response with an authenticated request can race the write and get
        # "user not found". Commit before returning so every session this
        # method issues (register, login, refresh, all three 2FA challenge
        # paths) is durably visible the instant the client has the token.
        await self.session.commit()

        return SessionResponse(
            access_token=access_token,
            access_token_expires_at=access_expires,
            user=self._user_response(user),
            workspace=WorkspaceResponse(
                id=workspace.id,
                name=workspace.name,
                plan=workspace.plan,
                region=workspace.region,
            ),
        )

    async def _audit(
        self,
        *,
        workspace_id: UUID | None,
        actor_user_id: UUID | None,
        action: str,
        tone: AuditTone,
        request: Request | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        await self.audit.create(
            AuditLog(
                workspace_id=workspace_id,
                actor_user_id=actor_user_id,
                actor_type=AuditActorType.human if actor_user_id else AuditActorType.system,
                action=action,
                tone=tone,
                metadata_=metadata or {},
                ip_address=request.client.host if request and request.client else None,
                user_agent=request.headers.get("User-Agent") if request else None,
            )
        )

    async def _get_user_workspace(self, user_id: UUID) -> Workspace:
        membership = await self.workspaces.get_membership_for_user(user_id)
        if membership is None:
            raise AppError("Workspace not found.", "workspace.not_found", 500)
        workspace = await self.workspaces.get_workspace(membership.workspace_id)
        if workspace is None:
            raise AppError("Workspace not found.", "workspace.not_found", 500)
        return workspace

    async def _workspace_id_for_user(self, user_id: UUID | None) -> UUID | None:
        if user_id is None:
            return None
        membership = await self.workspaces.get_membership_for_user(user_id)
        return membership.workspace_id if membership else None

    async def _current_session_id(self, request: Request) -> UUID | None:
        raw = request.cookies.get(self.settings.refresh_cookie_name)
        if not raw:
            return None
        stored = await self.sessions.get_by_token_hash(hash_token(raw))
        return stored.id if stored else None

    def _set_refresh_cookie(self, response: Response, token: str) -> None:
        response.set_cookie(
            key=self.settings.refresh_cookie_name,
            value=token,
            httponly=True,
            secure=self.settings.refresh_cookie_secure,
            samesite=self.settings.refresh_cookie_samesite,
            path=self.settings.refresh_cookie_path,
            domain=self.settings.refresh_cookie_domain,
            max_age=self.settings.refresh_token_sliding_days * 86400,
        )

    def _clear_refresh_cookie(self, response: Response) -> None:
        response.delete_cookie(
            key=self.settings.refresh_cookie_name,
            path=self.settings.refresh_cookie_path,
            domain=self.settings.refresh_cookie_domain,
        )

    def _user_response(self, user: User) -> UserProfileResponse:
        return UserProfileResponse(
            id=user.id,
            email=user.email,
            full_name=user.full_name,
            email_verified=user.email_verified_at is not None,
            marketing_opt_in=user.marketing_opt_in,
            onboarding_completed=user.onboarding_completed_at is not None,
            created_at=user.created_at,
        )

    async def _store_challenge(self, token: str, payload: dict[str, Any]) -> None:
        from app.db.session import get_redis

        await get_redis().setex(f"2fa_challenge:{token}", 600, json.dumps(payload))

    async def _get_valid_challenge(self, token: str) -> dict[str, Any]:
        from app.db.session import get_redis

        raw = await get_redis().get(f"2fa_challenge:{token}")
        if raw is None:
            raise ValidationAppError("Challenge expired.", "auth.challenge_expired")
        payload: dict[str, Any] = json.loads(raw)
        return payload

    async def _increment_challenge_attempts(self, token: str, payload: dict[str, Any]) -> None:
        payload["attempts"] = int(payload.get("attempts", 0)) + 1
        if payload["attempts"] >= 5:
            await self._clear_challenge(token)
            raise ValidationAppError("Too many attempts.", "auth.challenge_attempts_exceeded")
        await self._store_challenge(token, payload)
        await self.rate_limiter.enforce(
            f"2fa:challenge:account:{payload['user_id']}", 10, 3600, "Too many 2FA attempts."
        )

    async def _clear_challenge(self, token: str) -> None:
        from app.db.session import get_redis

        await get_redis().delete(f"2fa_challenge:{token}", f"2fa_challenge_sms:{token}")
