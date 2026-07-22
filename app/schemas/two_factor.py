from uuid import UUID

from pydantic import BaseModel, Field


class TotpConfirmRequest(BaseModel):
    code: str = Field(min_length=6, max_length=6)


class SmsInitRequest(BaseModel):
    phone: str = Field(min_length=9)


class SmsConfirmRequest(BaseModel):
    code: str = Field(min_length=6, max_length=6)


class RecoveryRegenerateRequest(BaseModel):
    password: str


class ChallengeTotpRequest(BaseModel):
    challenge_token: str
    code: str = Field(min_length=6, max_length=6)


class ChallengeSmsSendRequest(BaseModel):
    challenge_token: str


class ChallengeSmsVerifyRequest(BaseModel):
    challenge_token: str
    code: str = Field(min_length=6, max_length=6)


class ChallengeRecoveryRequest(BaseModel):
    challenge_token: str
    code: str = Field(min_length=8)


class TotpInitResponse(BaseModel):
    secret: str
    provisioning_uri: str
    method_id: UUID


class RecoveryCodesResponse(BaseModel):
    recovery_codes: list[str]


class TwoFactorMethodResponse(BaseModel):
    id: UUID
    method_type: str
    status: str
    is_primary: bool
    phone_last_four: str | None = None


class TwoFactorStatusResponse(BaseModel):
    methods: list[TwoFactorMethodResponse]
    unused_recovery_codes: int
