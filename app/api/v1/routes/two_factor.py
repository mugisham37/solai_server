from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response, status

from app.api.deps import get_current_user, get_two_factor_service
from app.models.user import User
from app.schemas.common import MessageResponse
from app.schemas.session import SessionResponse
from app.schemas.two_factor import (
    ChallengeRecoveryRequest,
    ChallengeSmsSendRequest,
    ChallengeSmsVerifyRequest,
    ChallengeTotpRequest,
    RecoveryCodesResponse,
    RecoveryRegenerateRequest,
    SmsConfirmRequest,
    SmsInitRequest,
    TotpConfirmRequest,
    TotpInitResponse,
    TwoFactorStatusResponse,
)
from app.services.two_factor import TwoFactorService

router = APIRouter(prefix="/auth/2fa", tags=["two-factor"])


@router.post("/totp/init", response_model=TotpInitResponse)
async def totp_init(
    user: Annotated[User, Depends(get_current_user)],
    service: Annotated[TwoFactorService, Depends(get_two_factor_service)],
) -> TotpInitResponse:
    return await service.totp_init(user)


@router.post("/totp/confirm", response_model=RecoveryCodesResponse)
async def totp_confirm(
    body: TotpConfirmRequest,
    user: Annotated[User, Depends(get_current_user)],
    service: Annotated[TwoFactorService, Depends(get_two_factor_service)],
) -> RecoveryCodesResponse:
    return await service.totp_confirm(user, body.code)


@router.post("/sms/init", response_model=MessageResponse)
async def sms_init(
    body: SmsInitRequest,
    background_tasks: BackgroundTasks,
    user: Annotated[User, Depends(get_current_user)],
    service: Annotated[TwoFactorService, Depends(get_two_factor_service)],
) -> MessageResponse:
    await service.sms_init(user, body.phone, background_tasks)
    return MessageResponse(message="Verification code sent.")


@router.post("/sms/resend", response_model=MessageResponse)
async def sms_resend(
    body: SmsInitRequest,
    background_tasks: BackgroundTasks,
    user: Annotated[User, Depends(get_current_user)],
    service: Annotated[TwoFactorService, Depends(get_two_factor_service)],
) -> MessageResponse:
    await service.sms_init(user, body.phone, background_tasks)
    return MessageResponse(message="Verification code sent.")


@router.post("/sms/confirm", response_model=RecoveryCodesResponse)
async def sms_confirm(
    body: SmsConfirmRequest,
    user: Annotated[User, Depends(get_current_user)],
    service: Annotated[TwoFactorService, Depends(get_two_factor_service)],
) -> RecoveryCodesResponse:
    return await service.sms_confirm(user, body.code)


@router.post("/recovery-codes/regenerate", response_model=RecoveryCodesResponse)
async def regenerate_recovery_codes(
    body: RecoveryRegenerateRequest,
    user: Annotated[User, Depends(get_current_user)],
    service: Annotated[TwoFactorService, Depends(get_two_factor_service)],
) -> RecoveryCodesResponse:
    return await service.regenerate_recovery_codes(user, body.password)


@router.get("/status", response_model=TwoFactorStatusResponse)
async def two_factor_status(
    user: Annotated[User, Depends(get_current_user)],
    service: Annotated[TwoFactorService, Depends(get_two_factor_service)],
) -> TwoFactorStatusResponse:
    return await service.get_2fa_status(user)


@router.delete("/methods/{method_id}", status_code=status.HTTP_204_NO_CONTENT)
async def disable_method(
    method_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    service: Annotated[TwoFactorService, Depends(get_two_factor_service)],
) -> None:
    await service.disable_2fa_method(user, method_id)


challenge_router = APIRouter(prefix="/auth/2fa/challenge", tags=["two-factor-challenge"])


@challenge_router.post("/totp", response_model=SessionResponse)
async def challenge_totp(
    body: ChallengeTotpRequest,
    request: Request,
    response: Response,
    service: Annotated[TwoFactorService, Depends(get_two_factor_service)],
) -> SessionResponse:
    return await service.challenge_totp(
        challenge_token=body.challenge_token,
        code=body.code,
        request=request,
        response=response,
    )


@challenge_router.post("/sms/send", response_model=MessageResponse)
async def challenge_sms_send(
    body: ChallengeSmsSendRequest,
    background_tasks: BackgroundTasks,
    service: Annotated[TwoFactorService, Depends(get_two_factor_service)],
) -> MessageResponse:
    await service.challenge_sms_send(body.challenge_token, background_tasks)
    return MessageResponse(message="SMS code sent.")


@challenge_router.post("/sms/verify", response_model=SessionResponse)
async def challenge_sms_verify(
    body: ChallengeSmsVerifyRequest,
    request: Request,
    response: Response,
    service: Annotated[TwoFactorService, Depends(get_two_factor_service)],
) -> SessionResponse:
    return await service.challenge_sms_verify(
        challenge_token=body.challenge_token,
        code=body.code,
        request=request,
        response=response,
    )


@challenge_router.post("/recovery", response_model=SessionResponse)
async def challenge_recovery(
    body: ChallengeRecoveryRequest,
    request: Request,
    response: Response,
    background_tasks: BackgroundTasks,
    service: Annotated[TwoFactorService, Depends(get_two_factor_service)],
) -> SessionResponse:
    return await service.challenge_recovery(
        challenge_token=body.challenge_token,
        code=body.code,
        request=request,
        response=response,
        background_tasks=background_tasks,
    )
