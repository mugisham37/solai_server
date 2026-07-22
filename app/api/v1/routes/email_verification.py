from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Request

from app.api.deps import get_current_user, get_email_verification_service
from app.models.user import User
from app.schemas.common import MessageResponse
from app.schemas.verification import EmailVerifyRequest
from app.services.email_verification import EmailVerificationService

router = APIRouter(prefix="/auth/email", tags=["email-verification"])


@router.post("/send-code", response_model=MessageResponse)
async def send_code(
    user: Annotated[User, Depends(get_current_user)],
    background_tasks: BackgroundTasks,
    service: Annotated[EmailVerificationService, Depends(get_email_verification_service)],
) -> MessageResponse:
    await service.send_email_verification(user, background_tasks)
    return MessageResponse(message="Verification code sent.")


@router.post("/verify", response_model=MessageResponse)
async def verify_email(
    body: EmailVerifyRequest,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    service: Annotated[EmailVerificationService, Depends(get_email_verification_service)],
) -> MessageResponse:
    await service.verify_email(user, body.code, request)
    return MessageResponse(message="Email verified successfully.")
