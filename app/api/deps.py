from __future__ import annotations

from collections.abc import Callable
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import AuthenticationError, AuthorizationError
from app.core.security import decode_access_token
from app.db.session import get_db_session
from app.models.user import User
from app.models.workspace import TeamRole, Workspace, WorkspaceMembership
from app.repositories.user import UserRepository
from app.repositories.workspace import WorkspaceRepository
from app.services.audit import AuditService
from app.services.auth import AuthService
from app.services.base import ROLE_ORDER
from app.services.email_verification import EmailVerificationService
from app.services.password import PasswordService
from app.services.password_reset import PasswordResetService
from app.services.session import SessionService
from app.services.two_factor import TwoFactorService

bearer_scheme = HTTPBearer(auto_error=False)


async def get_auth_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AuthService:
    return AuthService(session)


async def get_two_factor_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> TwoFactorService:
    return TwoFactorService(session)


async def get_password_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> PasswordService:
    return PasswordService(session)


async def get_password_reset_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> PasswordResetService:
    return PasswordResetService(session)


async def get_email_verification_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> EmailVerificationService:
    return EmailVerificationService(session)


async def get_session_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> SessionService:
    return SessionService(session)


async def get_audit_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AuditService:
    return AuditService(session)


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AuthenticationError()
    try:
        payload = decode_access_token(credentials.credentials)
    except jwt.PyJWTError as exc:
        raise AuthenticationError("Invalid access token.", "auth.invalid_token") from exc
    user_id = UUID(str(payload["sub"]))
    user = await UserRepository(session).get_by_id(user_id)
    if user is None:
        raise AuthenticationError("User not found.", "auth.user_not_found")
    return user


async def get_current_workspace(
    user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    workspace_header: Annotated[str | None, Header(alias="X-Workspace-ID")] = None,
) -> tuple[Workspace, WorkspaceMembership]:
    repo = WorkspaceRepository(session)
    memberships = await repo.list_memberships(user.id)
    if not memberships:
        raise AuthenticationError("No workspace membership.", "auth.no_workspace")
    if workspace_header:
        membership = next((m for m in memberships if str(m.workspace_id) == workspace_header), None)
        if membership is None:
            raise AuthorizationError("Not a member of this workspace.", "auth.workspace_forbidden")
    else:
        membership = memberships[0]
    workspace = await repo.get_workspace(membership.workspace_id)
    if workspace is None:
        raise AuthenticationError("Workspace not found.", "auth.workspace_not_found")
    return workspace, membership


def require_role(minimum_role: TeamRole) -> Callable[..., object]:
    async def dependency(
        workspace_ctx: Annotated[
            tuple[Workspace, WorkspaceMembership], Depends(get_current_workspace)
        ],
    ) -> tuple[Workspace, WorkspaceMembership]:
        _, membership = workspace_ctx
        if ROLE_ORDER[membership.role] < ROLE_ORDER[minimum_role]:
            raise AuthorizationError(
                f"Requires {minimum_role.value} role or higher.",
                "auth.insufficient_role",
            )
        return workspace_ctx

    return dependency


async def verify_cookie_csrf(request: Request) -> None:
    settings = get_settings()
    if request.url.path.endswith(("/refresh", "/logout", "/logout-all")):
        origin = request.headers.get("origin") or request.headers.get("referer")
        if origin and not any(origin.startswith(o) for o in settings.cors_origins_list):
            raise AuthenticationError("Invalid origin.", "auth.invalid_origin")
