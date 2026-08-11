"""Payout / account creation — signup + destination bind + draft migration."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_token, mint_session_token, new_id
from app.models.draft import DraftRow
from app.models.shop import IdempotencyKeyRow, PhoneVerificationRow, ShopRow, ShopSessionRow
from app.otp.service import OtpService
from app.payments.fake import FakePaymentProvider, PaymentProvider
from app.schemas.draft import Draft
from app.schemas.payout import (
    PAYOUT_TERMS_VERSION,
    AccountFail,
    AccountOk,
    AccountResult,
    CheckPhoneResponse,
    CreateAccountParams,
    HolderInfo,
    NameEnquiryInput,
    SendOtpResult,
    VerifyOtpResult,
)

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def slugify_shop_name(name: str) -> str:
    base = _SLUG_RE.sub("-", name.strip().lower()).strip("-")
    base = base[:30] or "shop"
    if len(base) < 3:
        base = f"{base}shop"
    return base


class PayoutService:
    def __init__(
        self,
        session: AsyncSession,
        otp: OtpService,
        payments: PaymentProvider | None = None,
    ) -> None:
        self._session = session
        self._otp = otp
        self._payments = payments or FakePaymentProvider()

    async def check_phone_registered(self, phone_e164: str) -> CheckPhoneResponse:
        row = (
            await self._session.execute(select(ShopRow).where(ShopRow.phone_e164 == phone_e164))
        ).scalar_one_or_none()
        if row is None:
            return CheckPhoneResponse(registered=False)
        return CheckPhoneResponse(registered=True, shopName=row.name)

    async def send_otp(
        self, phone_e164: str, channel: str, *, ip: str | None = None
    ) -> SendOtpResult:
        registered = await self.check_phone_registered(phone_e164)
        return await self._otp.send(
            phone_e164,
            channel,  # type: ignore[arg-type]
            ip=ip,
            phone_already_registered=registered.registered,
        )

    async def verify_otp(self, phone_e164: str, code: str) -> VerifyOtpResult:
        return await self._otp.verify(phone_e164, code)

    async def name_enquiry(self, input_data: NameEnquiryInput) -> HolderInfo:
        return await self._payments.name_enquiry(input_data)

    async def create_account(self, params: CreateAccountParams) -> AccountResult:
        # Idempotency — return stored response if key seen.
        existing = (
            await self._session.execute(
                select(IdempotencyKeyRow).where(
                    IdempotencyKeyRow.key == params.idempotencyKey,
                    IdempotencyKeyRow.endpoint == "create_account",
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            payload = existing.response_payload
            if payload.get("ok") is True:
                return AccountOk.model_validate(payload)
            return AccountFail.model_validate(payload)

        if params.consentVersion != PAYOUT_TERMS_VERSION:
            fail = AccountFail(
                code="unknown",
                message=f"Consent version mismatch; expected {PAYOUT_TERMS_VERSION}",
            )
            await self._store_idempotency(params.idempotencyKey, fail)
            return fail

        if not await self._otp.is_phone_verified(params.phoneE164):
            fail = AccountFail(code="unknown", message="Phone not verified")
            await self._store_idempotency(params.idempotencyKey, fail)
            return fail

        conflict = await self.check_phone_registered(params.phoneE164)
        if conflict.registered:
            fail = AccountFail(code="conflict", message="Phone already registered")
            await self._store_idempotency(params.idempotencyKey, fail)
            return fail

        draft_row = await self._session.get(DraftRow, params.draftId)
        if draft_row is None:
            fail = AccountFail(code="unknown", message="Draft not found")
            await self._store_idempotency(params.idempotencyKey, fail)
            return fail

        shop_id = new_id()
        slug = await self._unique_slug(slugify_shop_name(params.shopName))
        shop = ShopRow(
            id=shop_id,
            phone_e164=params.phoneE164,
            name=params.shopName.strip(),
            slug=slug,
            plan="free",
            consent_version=params.consentVersion,
            payout_destination=params.destination.model_dump(mode="json"),
            draft_id=params.draftId,
            city="Kigali",
            currency="RWF",
            lang="en",
            delivery_enabled=True,
            pickup_enabled=False,
            notify_sms=True,
            notify_wa=True,
        )
        self._session.add(shop)

        # Migrate draft onto shop (same row, reparent).
        draft_row.shop_id = shop_id
        draft = Draft.model_validate(draft_row.payload)

        verification = PhoneVerificationRow(
            id=new_id(),
            phone_e164=params.phoneE164,
            verified_at=datetime.now(timezone.utc),
            channel="sms",
            shop_id=shop_id,
        )
        self._session.add(verification)

        raw_session = mint_session_token()
        session_row = ShopSessionRow(
            id=new_id(),
            shop_id=shop_id,
            token_hash=hash_token(raw_session),
            expires_at=datetime.now(timezone.utc) + timedelta(days=30),
        )
        self._session.add(session_row)
        await self._session.flush()

        ok = AccountOk(
            shopSlug=slug,
            accountId=shop_id,
            migratedDraft=draft,
            sessionToken=raw_session,
        )
        await self._store_idempotency(params.idempotencyKey, ok)
        return ok

    async def _unique_slug(self, base: str) -> str:
        candidate = base
        for i in range(0, 50):
            taken = (
                await self._session.execute(select(ShopRow).where(ShopRow.slug == candidate))
            ).scalar_one_or_none()
            if taken is None:
                return candidate
            suffix = f"-{i + 2}"
            candidate = f"{base[: 30 - len(suffix)]}{suffix}"
        return f"{base[:20]}-{new_id()[:8]}"

    async def _store_idempotency(
        self, key: str, result: AccountOk | AccountFail
    ) -> None:
        row = IdempotencyKeyRow(
            id=new_id(),
            key=key,
            endpoint="create_account",
            response_payload=result.model_dump(mode="json"),
        )
        self._session.add(row)
        await self._session.flush()
