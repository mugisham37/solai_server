"""Payout / account-creation wire schemas — mirror solai_web/src/types/payout.ts."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.draft import Draft

PAYOUT_TERMS_VERSION = "2026-08-01"
# assumed default — confirm before public launch (§10: production OTP rate
# limits — 5 verify attempts, 15-minute lockout).
OTP_MAX_ATTEMPTS = 5
OTP_LOCKOUT_MINUTES = 15
OTP_RESEND_SECONDS = 30

DestinationKind = Literal["wallet", "airtel", "bank"]
WalletMode = Literal["same", "other"]
PayoutRail = Literal["mtn-momo", "airtel-money", "mpesa", "bank"]
CountryCode = Literal["RW", "UG", "KE", "TZ"]
CurrencyCode = Literal["RWF", "UGX", "KES", "TZS"]


class StoredPayoutDestination(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rail: PayoutRail
    maskedIdentifier: str
    verifiedHolderName: str
    verifiedAt: str
    bankId: str | None = None
    bankName: str | None = None


class HolderInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    holderName: str
    maskedDestination: str
    railLabel: str


class NameEnquiryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    countryCode: CountryCode
    currency: CurrencyCode
    destinationKind: DestinationKind
    walletMode: WalletMode
    phoneE164: str
    walletPhoneE164: str | None = None
    airtelPhoneE164: str | None = None
    bankId: str | None = None
    accountNumber: str | None = None
    detectedNetworkId: str | None = None


class CreateAccountParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    draftId: str
    phoneE164: str
    shopName: str
    destination: StoredPayoutDestination
    consentVersion: str
    idempotencyKey: str


class AccountOk(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[True] = True
    shopSlug: str
    accountId: str
    migratedDraft: Draft
    sessionToken: str | None = None


class AccountFail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[False] = False
    code: Literal["partial", "conflict", "unknown"]
    message: str


AccountResult = Annotated[AccountOk | AccountFail, Field(discriminator="ok")]


class SignInRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phoneE164: str
    code: str


class SignInOk(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[True] = True
    shopSlug: str
    accountId: str
    sessionToken: str


class SignInFail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[False] = False
    # Same codes as VerifyOtpFail — a sign-in failure is an OTP-verify
    # failure in every case except the (rare, race-only) one where the
    # phone's shop disappeared between the "already registered" check and
    # this call.
    code: Literal["invalid", "locked", "expired", "rate_limited", "not_found"]
    message: str | None = None
    attemptsRemaining: int | None = None
    lockoutUntil: str | None = None


SignInResult = Annotated[SignInOk | SignInFail, Field(discriminator="ok")]


class CheckPhoneResponse(BaseModel):
    """What the "this number already has a shop" screen is allowed to claim.

    `productCount` and `joinedAt` exist so that screen can show real numbers
    instead of placeholders; both stay None for an unregistered phone.
    """

    registered: bool
    shopName: str | None = None
    productCount: int | None = None
    joinedAt: str | None = None


class SendOtpOk(BaseModel):
    ok: Literal[True] = True
    resendAfterSeconds: int = OTP_RESEND_SECONDS


class SendOtpFail(BaseModel):
    ok: Literal[False] = False
    code: Literal["rate_limited", "in_use", "unsupported", "error", "not_found"]
    message: str | None = None


SendOtpResult = Annotated[SendOtpOk | SendOtpFail, Field(discriminator="ok")]


class VerifyOtpOk(BaseModel):
    ok: Literal[True] = True


class VerifyOtpFail(BaseModel):
    ok: Literal[False] = False
    code: Literal["invalid", "locked", "expired", "rate_limited"]
    attemptsRemaining: int | None = None
    lockoutUntil: str | None = None


VerifyOtpResult = Annotated[VerifyOtpOk | VerifyOtpFail, Field(discriminator="ok")]


class SendOtpRequest(BaseModel):
    phoneE164: str
    channel: Literal["sms", "voice"] = "sms"
    # "signup" (default) refuses to send to an already-registered phone —
    # that number already has a shop, so /account is the wrong next step.
    # "signin" is the inverse: it exists to send *to* an already-registered
    # phone, and refuses one with no shop instead.
    purpose: Literal["signup", "signin"] = "signup"


class VerifyOtpRequest(BaseModel):
    phoneE164: str
    code: str
