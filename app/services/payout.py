"""Payout / account creation — signup + destination bind + draft migration."""

from __future__ import annotations

import re
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_token, mint_session_token, new_id
from app.models.draft import DraftRow
from app.models.publish import ProductRow, SlugHistoryRow
from app.models.shop import IdempotencyKeyRow, PhoneVerificationRow, ShopRow, ShopSessionRow
from app.otp.service import OtpService
from app.payments.fake import FakePaymentProvider, PaymentProvider
from app.schemas.draft import Draft, draft_from_payload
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
    SignInFail,
    SignInOk,
    SignInResult,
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

    async def _shop_by_phone(self, phone_e164: str) -> ShopRow | None:
        return (
            await self._session.execute(select(ShopRow).where(ShopRow.phone_e164 == phone_e164))
        ).scalar_one_or_none()

    async def check_phone_registered(self, phone_e164: str) -> CheckPhoneResponse:
        row = await self._shop_by_phone(phone_e164)
        if row is None:
            return CheckPhoneResponse(registered=False)
        product_count = (
            await self._session.execute(
                select(func.count())
                .select_from(ProductRow)
                .where(ProductRow.shop_id == row.id, ProductRow.status != "draft")
            )
        ).scalar_one()
        return CheckPhoneResponse(
            registered=True,
            shopName=row.name,
            productCount=int(product_count),
            joinedAt=row.created_at.isoformat(),
        )

    async def send_otp(
        self,
        phone_e164: str,
        channel: str,
        *,
        ip: str | None = None,
        purpose: str = "signup",
    ) -> SendOtpResult:
        registered = await self.check_phone_registered(phone_e164)
        return await self._otp.send(
            phone_e164,
            channel,  # type: ignore[arg-type]
            ip=ip,
            purpose=purpose,  # type: ignore[arg-type]
            phone_registered=registered.registered,
        )

    async def verify_otp(self, phone_e164: str, code: str) -> VerifyOtpResult:
        return await self._otp.verify(phone_e164, code)

    async def sign_in(self, phone_e164: str, code: str) -> SignInResult:
        """Returning-seller sign-in: phone + OTP -> resume the existing shop
        session, minted exactly like create_account's (same cookie/header
        shape). Composition over OtpService.verify_otp and the same
        phone->shop lookup check_phone_registered already uses — not a new
        identity mechanism."""
        verify = await self._otp.verify(phone_e164, code)
        if not verify.ok:
            return SignInFail(
                code=verify.code,
                attemptsRemaining=verify.attemptsRemaining,
                lockoutUntil=verify.lockoutUntil,
            )

        shop = await self._shop_by_phone(phone_e164)
        if shop is None:
            return SignInFail(code="not_found", message="No shop found for this phone number")

        raw_session = mint_session_token()
        session_row = ShopSessionRow(
            id=new_id(),
            shop_id=shop.id,
            token_hash=hash_token(raw_session),
            expires_at=datetime.now(timezone.utc) + timedelta(days=30),
        )
        self._session.add(session_row)
        await self._session.flush()
        return SignInOk(shopSlug=shop.slug, accountId=shop.id, sessionToken=raw_session)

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
        draft = draft_from_payload(draft_row.payload)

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
        # assumed default — confirm before public launch (§10: shop slug
        # collisions resolve via numeric suffix, e.g. amara -> amara-2, never
        # an extra seller-facing prompt).
        candidate = base
        for i in range(0, 50):
            taken = (
                await self._session.execute(select(ShopRow).where(ShopRow.slug == candidate))
            ).scalar_one_or_none()
            # slug_history keeps retired slugs forever so old links keep
            # resolving, so a slug freed by a rename is still not reusable —
            # handing it to a new shop would route that shop's traffic to the
            # previous owner's current slug.
            historical = (
                await self._session.execute(
                    select(SlugHistoryRow).where(SlugHistoryRow.slug == candidate)
                )
            ).scalar_one_or_none()
            if taken is None and historical is None:
                return candidate
            suffix = f"-{i + 2}"
            candidate = f"{base[: 30 - len(suffix)]}{suffix}"
        # Lowercase hex only: the slug is the public URL and every lookup runs
        # through sanitise_slug(), so a mixed-case suffix would never resolve.
        return f"{base[:20]}-{secrets.token_hex(4)}"

    async def _store_idempotency(self, key: str, result: AccountOk | AccountFail) -> None:
        row = IdempotencyKeyRow(
            id=new_id(),
            key=key,
            endpoint="create_account",
            response_payload=result.model_dump(mode="json"),
        )
        self._session.add(row)
        await self._session.flush()
