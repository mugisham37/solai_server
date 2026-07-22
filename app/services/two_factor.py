from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

from fastapi import BackgroundTasks, Request, Response

from app.core.exceptions import (
    AuthenticationError,
    NotFoundError,
    RateLimitError,
    ValidationAppError,
)
from app.core.security import (
    build_totp_provisioning_uri,
    constant_time_compare,
    decrypt_value,
    encrypt_value,
    generate_numeric_code,
    generate_recovery_codes,
    generate_totp_secret,
    hash_recovery_code,
    hash_token,
    normalize_phone,
    verify_password,
    verify_recovery_code,
    verify_totp_code,
)
from app.models.audit import AuditTone
from app.models.two_factor import (
    RecoveryCode,
    TwoFactorMethod,
    TwoFactorMethodStatus,
    TwoFactorMethodType,
)
from app.models.user import User, UserStatus
from app.schemas.session import SessionResponse
from app.schemas.two_factor import (
    RecoveryCodesResponse,
    TotpInitResponse,
    TwoFactorMethodResponse,
    TwoFactorStatusResponse,
)
from app.services.base import ServiceBase


class TwoFactorService(ServiceBase):
    async def totp_init(self, user: User) -> TotpInitResponse:
        secret = generate_totp_secret()
        method = TwoFactorMethod(
            user_id=user.id,
            method_type=TwoFactorMethodType.totp,
            status=TwoFactorMethodStatus.pending,
            is_primary=True,
            totp_secret_encrypted=encrypt_value(secret, self.settings),
        )
        await self.two_factor.create_method(method)
        # See base.py::_issue_session for why this is needed — the
        # immediately-following confirm call must see this pending method.
        await self.session.commit()
        return TotpInitResponse(
            secret=secret,
            provisioning_uri=build_totp_provisioning_uri(user.email, secret),
            method_id=method.id,
        )

    async def totp_confirm(self, user: User, code: str) -> RecoveryCodesResponse:
        method = await self.two_factor.get_pending_method(user.id, TwoFactorMethodType.totp)
        if method is None or not method.totp_secret_encrypted:
            raise ValidationAppError("TOTP setup not started.", "auth.2fa_not_started")
        secret = decrypt_value(method.totp_secret_encrypted, self.settings)
        if not verify_totp_code(secret, code):
            raise ValidationAppError("Invalid authenticator code.", "auth.invalid_code")
        await self.two_factor.activate_method(method)
        codes = await self._create_recovery_codes(user.id)
        await self._audit(
            workspace_id=await self._workspace_id_for_user(user.id),
            actor_user_id=user.id,
            action="auth.2fa.method_added",
            tone=AuditTone.success,
            metadata={"method": "totp"},
        )
        # See base.py::_issue_session — commit before returning so an
        # immediate follow-up call (e.g. the status endpoint) sees the
        # newly activated method rather than racing the response.
        await self.session.commit()
        return RecoveryCodesResponse(recovery_codes=codes)

    async def sms_init(self, user: User, phone: str, background_tasks: BackgroundTasks) -> None:
        normalized = normalize_phone(phone)
        await self.rate_limiter.cooldown(f"sms:init:{user.id}:{normalized}", 60)
        await self._enforce_sms_daily_cap(user.id)

        code = generate_numeric_code()
        method = await self.two_factor.get_pending_method(user.id, TwoFactorMethodType.sms)
        if method is None:
            method = TwoFactorMethod(
                user_id=user.id,
                method_type=TwoFactorMethodType.sms,
                status=TwoFactorMethodStatus.pending,
                is_primary=False,
                phone_number_encrypted=encrypt_value(normalized, self.settings),
            )
            await self.two_factor.create_method(method)
        else:
            method.phone_number_encrypted = encrypt_value(normalized, self.settings)

        await self._store_sms_setup_code(user.id, code)
        await self.notifications.queue_sms(
            normalized,
            f"Your SolAI verification code is {code}.",
            background_tasks,
        )
        await self.rate_limiter.set_cooldown(f"sms:init:{user.id}:{normalized}", 60)
        await self._increment_sms_daily(user.id)
        # See base.py::_issue_session for why this is needed — both the
        # pending method and the queued outbox message must be visible to
        # whatever request comes next (confirm, or a DB-backed code lookup).
        await self.session.commit()

    async def sms_confirm(self, user: User, code: str) -> RecoveryCodesResponse:
        stored = await self._get_sms_setup_code(user.id)
        if stored is None or not constant_time_compare(stored, hash_token(code)):
            raise ValidationAppError("Invalid SMS code.", "auth.invalid_code")
        method = await self.two_factor.get_pending_method(user.id, TwoFactorMethodType.sms)
        if method is None:
            raise ValidationAppError("SMS setup not started.", "auth.2fa_not_started")
        await self.two_factor.activate_method(method)
        await self._clear_sms_setup_code(user.id)
        codes = await self._create_recovery_codes(user.id)
        await self._audit(
            workspace_id=await self._workspace_id_for_user(user.id),
            actor_user_id=user.id,
            action="auth.2fa.method_added",
            tone=AuditTone.success,
            metadata={"method": "sms"},
        )
        # See base.py::_issue_session for why this is needed.
        await self.session.commit()
        return RecoveryCodesResponse(recovery_codes=codes)

    async def regenerate_recovery_codes(self, user: User, password: str) -> RecoveryCodesResponse:
        if not user.password_hash or not verify_password(user.password_hash, password):
            raise AuthenticationError("Current password is incorrect.", "auth.invalid_password")
        codes = await self._create_recovery_codes(user.id)
        await self._audit(
            workspace_id=await self._workspace_id_for_user(user.id),
            actor_user_id=user.id,
            action="auth.2fa.recovery_codes_regenerated",
            tone=AuditTone.warning,
        )
        # See base.py::_issue_session for why this is needed.
        await self.session.commit()
        return RecoveryCodesResponse(recovery_codes=codes)

    async def get_2fa_status(self, user: User) -> TwoFactorStatusResponse:
        methods = await self.two_factor.list_active_methods(user.id)
        method_responses: list[TwoFactorMethodResponse] = []
        for method in methods:
            phone_last_four = None
            if method.phone_number_encrypted:
                phone = decrypt_value(method.phone_number_encrypted, self.settings)
                phone_last_four = phone[-4:]
            method_responses.append(
                TwoFactorMethodResponse(
                    id=method.id,
                    method_type=method.method_type.value,
                    status=method.status.value,
                    is_primary=method.is_primary,
                    phone_last_four=phone_last_four,
                )
            )
        unused = await self.two_factor.count_unused_recovery_codes(user.id)
        return TwoFactorStatusResponse(methods=method_responses, unused_recovery_codes=unused)

    async def disable_2fa_method(self, user: User, method_id: UUID) -> None:
        method = await self.two_factor.get_method(method_id, user.id)
        if method is None or method.status != TwoFactorMethodStatus.active:
            raise NotFoundError("2FA method not found.", "auth.2fa_not_found")
        await self.two_factor.disable_method(method)
        await self._audit(
            workspace_id=await self._workspace_id_for_user(user.id),
            actor_user_id=user.id,
            action="auth.2fa.method_disabled",
            tone=AuditTone.warning,
            metadata={"method_id": str(method_id)},
        )
        # See base.py::_issue_session for why this is needed.
        await self.session.commit()

    async def challenge_totp(
        self, challenge_token: str, code: str, request: Request, response: Response
    ) -> SessionResponse:
        payload = await self._get_valid_challenge(challenge_token)
        user = await self._get_active_user(UUID(payload["user_id"]))
        methods = await self.two_factor.list_active_methods(user.id)
        totp_method = next((m for m in methods if m.method_type == TwoFactorMethodType.totp), None)
        if totp_method is None or not totp_method.totp_secret_encrypted:
            raise ValidationAppError("Authenticator not configured.", "auth.2fa_not_configured")
        secret = decrypt_value(totp_method.totp_secret_encrypted, self.settings)
        if not verify_totp_code(secret, code):
            await self._increment_challenge_attempts(challenge_token, payload)
            raise ValidationAppError("Invalid authenticator code.", "auth.invalid_code")
        await self._clear_challenge(challenge_token)
        workspace = await self._get_user_workspace(user.id)
        await self._audit(
            workspace_id=workspace.id,
            actor_user_id=user.id,
            action="auth.login.success",
            tone=AuditTone.success,
            request=request,
            metadata={"via": "totp"},
        )
        return await self._issue_session(user, workspace, request, response)

    async def challenge_sms_send(
        self, challenge_token: str, background_tasks: BackgroundTasks
    ) -> None:
        payload = await self._get_valid_challenge(challenge_token)
        await self.rate_limiter.cooldown(f"challenge:sms:{challenge_token}", 60)
        user = await self._get_active_user(UUID(payload["user_id"]))
        methods = await self.two_factor.list_active_methods(user.id)
        sms_method = next((m for m in methods if m.method_type == TwoFactorMethodType.sms), None)
        if sms_method is None or not sms_method.phone_number_encrypted:
            raise ValidationAppError("SMS backup not configured.", "auth.sms_not_configured")
        phone = decrypt_value(sms_method.phone_number_encrypted, self.settings)
        code = generate_numeric_code()
        await self._store_challenge_sms_code(challenge_token, hash_token(code))
        await self.notifications.queue_sms(
            phone, f"Your SolAI login code is {code}.", background_tasks
        )
        await self.rate_limiter.set_cooldown(f"challenge:sms:{challenge_token}", 60)
        # See base.py::_issue_session for why this is needed — the queued
        # outbox message must be visible to a client that reads it back
        # right after this response.
        await self.session.commit()

    async def challenge_sms_verify(
        self, challenge_token: str, code: str, request: Request, response: Response
    ) -> SessionResponse:
        payload = await self._get_valid_challenge(challenge_token)
        stored = await self._get_challenge_sms_code(challenge_token)
        if stored is None or not constant_time_compare(stored, hash_token(code)):
            await self._increment_challenge_attempts(challenge_token, payload)
            raise ValidationAppError("Invalid SMS code.", "auth.invalid_code")
        await self._clear_challenge(challenge_token)
        user = await self._get_active_user(UUID(payload["user_id"]))
        workspace = await self._get_user_workspace(user.id)
        await self._audit(
            workspace_id=workspace.id,
            actor_user_id=user.id,
            action="auth.login.success",
            tone=AuditTone.success,
            request=request,
            metadata={"via": "sms"},
        )
        return await self._issue_session(user, workspace, request, response)

    async def challenge_recovery(
        self,
        challenge_token: str,
        code: str,
        request: Request,
        response: Response,
        background_tasks: BackgroundTasks,
    ) -> SessionResponse:
        payload = await self._get_valid_challenge(challenge_token)
        user = await self._get_active_user(UUID(payload["user_id"]))
        normalized = code.strip().upper()
        codes = await self.two_factor.find_unused_recovery_code(user.id)
        matched: RecoveryCode | None = None
        for item in codes:
            if verify_recovery_code(item.code_hash, normalized):
                matched = item
                break
        if matched is None:
            await self._increment_challenge_attempts(challenge_token, payload)
            raise ValidationAppError("Invalid recovery code.", "auth.invalid_recovery_code")
        await self.two_factor.mark_recovery_used(matched)
        await self._clear_challenge(challenge_token)
        workspace = await self._get_user_workspace(user.id)
        await self._audit(
            workspace_id=workspace.id,
            actor_user_id=user.id,
            action="auth.2fa.recovery_code_used",
            tone=AuditTone.danger,
            request=request,
        )
        await self.notifications.queue_email(
            user.email,
            "Recovery code used on your SolAI account",
            "A recovery code was used to sign in. If this wasn't you, reset your password "
            "immediately.",
            background_tasks,
        )
        return await self._issue_session(user, workspace, request, response)

    async def _create_recovery_codes(self, user_id: UUID) -> list[str]:
        batch_id = uuid4()
        plain_codes = generate_recovery_codes(10)
        records = [
            RecoveryCode(user_id=user_id, code_hash=hash_recovery_code(code), batch_id=batch_id)
            for code in plain_codes
        ]
        await self.two_factor.create_recovery_codes(records)
        await self.two_factor.invalidate_recovery_batches(user_id, batch_id)
        return plain_codes

    async def _get_active_user(self, user_id: UUID) -> User:
        user = await self.users.get_by_id(user_id)
        if user is None or user.status != UserStatus.active:
            raise AuthenticationError("Account unavailable.", "auth.account_unavailable")
        return user

    async def _store_sms_setup_code(self, user_id: UUID, code: str) -> None:
        from app.db.session import get_redis

        await get_redis().setex(f"sms_setup:{user_id}", 600, hash_token(code))

    async def _get_sms_setup_code(self, user_id: UUID) -> str | None:
        from app.db.session import get_redis

        return await get_redis().get(f"sms_setup:{user_id}")

    async def _clear_sms_setup_code(self, user_id: UUID) -> None:
        from app.db.session import get_redis

        await get_redis().delete(f"sms_setup:{user_id}")

    async def _store_challenge_sms_code(self, token: str, code_hash: str) -> None:
        from app.db.session import get_redis

        await get_redis().setex(f"2fa_challenge_sms:{token}", 600, code_hash)

    async def _get_challenge_sms_code(self, token: str) -> str | None:
        from app.db.session import get_redis

        return await get_redis().get(f"2fa_challenge_sms:{token}")

    async def _enforce_sms_daily_cap(self, user_id: UUID) -> None:
        from app.db.session import get_redis

        key = f"sms_daily:{user_id}:{datetime.now(UTC).date().isoformat()}"
        count = await get_redis().get(key)
        if count and int(count) >= 5:
            raise RateLimitError(
                "Daily SMS limit reached.", retry_after=3600, code="auth.sms_daily_limit"
            )

    async def _increment_sms_daily(self, user_id: UUID) -> None:
        from app.db.session import get_redis

        key = f"sms_daily:{user_id}:{datetime.now(UTC).date().isoformat()}"
        count = await get_redis().incr(key)
        if count == 1:
            await get_redis().expire(key, 86400)
