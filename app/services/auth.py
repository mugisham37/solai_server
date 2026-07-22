from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from fastapi import Request, Response

from app.core.exceptions import (
    AuthenticationError,
    ConflictError,
    RateLimitError,
    ValidationAppError,
)
from app.core.security import (
    dummy_password_verify,
    generate_opaque_token,
    hash_password,
    hash_token,
    validate_password_strength,
    verify_password,
)
from app.models.audit import AuditTone
from app.models.session import RevokedReason
from app.models.user import User, UserStatus
from app.models.workspace import MembershipStatus, TeamRole, Workspace, WorkspaceMembership
from app.schemas.session import SessionResponse, TwoFactorRequiredResponse
from app.schemas.user import UserProfileResponse
from app.services.base import ServiceBase


class AuthService(ServiceBase):
    async def register(
        self,
        name: str,
        email: str,
        password: str,
        terms_accepted: bool,
        marketing_opt_in: bool,
        request: Request,
        response: Response,
    ) -> SessionResponse:
        if not terms_accepted:
            raise ValidationAppError("You must accept the Terms of Service.", "auth.terms_required")
        await self.rate_limiter.enforce(
            f"register:ip:{request.client.host if request.client else 'unknown'}",
            5,
            3600,
            "Too many registration attempts.",
        )
        if await self.users.email_exists(email):
            raise ConflictError("This email is already registered.", "auth.email_taken")
        validate_password_strength(password)

        user = User(
            email=email.lower(),
            full_name=name,
            password_hash=hash_password(password),
            marketing_opt_in=marketing_opt_in,
            password_changed_at=datetime.now(UTC),
        )
        await self.users.create(user)

        workspace = Workspace(name=f"{name}'s Workspace", plan="Free", region="Africa (Kigali)")
        await self.workspaces.create_workspace(workspace)
        membership = WorkspaceMembership(
            workspace_id=workspace.id,
            user_id=user.id,
            role=TeamRole.Owner,
            status=MembershipStatus.active,
            joined_at=datetime.now(UTC),
        )
        await self.workspaces.create_membership(membership)

        await self._audit(
            workspace_id=workspace.id,
            actor_user_id=user.id,
            action="auth.register",
            tone=AuditTone.success,
            request=request,
        )
        return await self._issue_session(user, workspace, request, response)

    async def login(
        self,
        email: str,
        password: str,
        request: Request,
        response: Response,
    ) -> SessionResponse | TwoFactorRequiredResponse:
        ip = request.client.host if request.client else "unknown"
        await self.rate_limiter.enforce(f"login:ip:{ip}", 10, 900, "Too many login attempts.")

        user = await self.users.get_by_email(email)
        if user is None:
            dummy_password_verify()
            await self._audit_login_failed(None, request)
            raise AuthenticationError("Invalid email or password.", "auth.invalid_credentials")

        account_key = str(user.id)
        locked_for = await self.lockout.is_locked(account_key, user.lockout_until)
        if locked_for:
            raise RateLimitError(
                "Account temporarily locked.", retry_after=locked_for, code="auth.account_locked"
            )

        await self.rate_limiter.enforce(
            f"login:account:{account_key}", 5, 900, "Too many login attempts for this account."
        )

        if not user.password_hash or not verify_password(user.password_hash, password):
            lockout = await self.lockout.record_failure(account_key)
            if lockout:
                await self.users.set_lockout_until(user.id, datetime.now(UTC) + lockout)
                await self._audit(
                    workspace_id=await self._workspace_id_for_user(user.id),
                    actor_user_id=user.id,
                    action="auth.login.locked",
                    tone=AuditTone.danger,
                    request=request,
                )
            await self._audit_login_failed(user.id, request)
            raise AuthenticationError("Invalid email or password.", "auth.invalid_credentials")

        await self.lockout.clear_failures(account_key)
        await self.users.set_lockout_until(user.id, None)

        active_methods = await self.two_factor.list_active_methods(user.id)
        if active_methods:
            challenge_token = generate_opaque_token()
            methods = [m.method_type.value for m in active_methods]
            await self._store_challenge(
                challenge_token,
                {"user_id": str(user.id), "methods": methods, "attempts": 0},
            )
            return TwoFactorRequiredResponse(
                challenge_token=challenge_token,
                methods=methods,
            )

        workspace = await self._get_user_workspace(user.id)
        await self._audit(
            workspace_id=workspace.id,
            actor_user_id=user.id,
            action="auth.login.success",
            tone=AuditTone.success,
            request=request,
        )
        return await self._issue_session(user, workspace, request, response)

    async def refresh(self, request: Request, response: Response) -> SessionResponse:
        raw_token = request.cookies.get(self.settings.refresh_cookie_name)
        if not raw_token:
            raise AuthenticationError("Refresh token missing.", "auth.refresh_missing")

        token_hash = hash_token(raw_token)
        stored = await self.sessions.get_by_token_hash(token_hash)
        if stored is None:
            raise AuthenticationError("Invalid refresh token.", "auth.invalid_refresh")

        if stored.revoked_at is not None:
            await self.sessions.revoke_family(stored.family_id, RevokedReason.reuse_detected)
            await self._audit(
                workspace_id=await self._workspace_id_for_user(stored.user_id),
                actor_user_id=stored.user_id,
                action="auth.session.reuse_detected",
                tone=AuditTone.danger,
                request=request,
            )
            raise AuthenticationError("Session reuse detected.", "auth.session_reuse")

        if stored.expires_at < datetime.now(UTC):
            await self.sessions.revoke(stored, RevokedReason.expired)
            raise AuthenticationError("Refresh token expired.", "auth.refresh_expired")

        await self.rate_limiter.enforce(
            f"refresh:family:{stored.family_id}", 30, 60, "Too many refresh attempts."
        )

        user = await self.users.get_by_id(stored.user_id)
        if user is None or user.status != UserStatus.active:
            raise AuthenticationError("Account unavailable.", "auth.account_unavailable")

        await self.sessions.revoke(stored, RevokedReason.logout)
        workspace = await self._get_user_workspace(user.id)
        return await self._issue_session(
            user,
            workspace,
            request,
            response,
            family_id=stored.family_id,
            family_created_at=stored.created_at,
        )

    async def logout(self, request: Request, response: Response) -> None:
        raw_token = request.cookies.get(self.settings.refresh_cookie_name)
        if raw_token:
            stored = await self.sessions.get_by_token_hash(hash_token(raw_token))
            if stored and stored.revoked_at is None:
                await self.sessions.revoke(stored, RevokedReason.logout)
                await self._audit(
                    workspace_id=await self._workspace_id_for_user(stored.user_id),
                    actor_user_id=stored.user_id,
                    action="auth.logout",
                    tone=AuditTone.info,
                    request=request,
                )
                # See base.py::_issue_session — a revoke must be visible to
                # any other device attempting to use that session right away.
                await self.session.commit()
        self._clear_refresh_cookie(response)

    async def logout_all(self, user: User, request: Request, response: Response) -> None:
        await self.sessions.revoke_all_for_user(user.id, RevokedReason.logout)
        await self._audit(
            workspace_id=await self._workspace_id_for_user(user.id),
            actor_user_id=user.id,
            action="auth.logout_all",
            tone=AuditTone.warning,
            request=request,
        )
        # See base.py::_issue_session — every revoked session must be
        # immediately unusable on other devices, not just this cookie.
        await self.session.commit()
        self._clear_refresh_cookie(response)

    async def get_profile(self, user: User) -> UserProfileResponse:
        return self._user_response(user)

    async def update_profile(self, user: User, full_name: str | None) -> UserProfileResponse:
        if full_name is not None:
            user.full_name = full_name
            await self.users.update(user)
            # See base.py::_issue_session for why this is needed.
            await self.session.commit()
        return self._user_response(user)

    async def complete_onboarding(self, user: User) -> UserProfileResponse:
        if user.onboarding_completed_at is None:
            user.onboarding_completed_at = datetime.now(UTC)
            await self.users.update(user)
            # See base.py::_issue_session for why this is needed.
            await self.session.commit()
        return self._user_response(user)

    async def _audit_login_failed(self, user_id: UUID | None, request: Request) -> None:
        await self._audit(
            workspace_id=await self._workspace_id_for_user(user_id) if user_id else None,
            actor_user_id=user_id,
            action="auth.login.failed",
            tone=AuditTone.warning,
            request=request,
        )
