from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response, status

from app.api.deps import (
    get_auth_service,
    get_current_user,
    get_password_reset_service,
    verify_cookie_csrf,
)
from app.models.user import User
from app.schemas.common import MessageResponse
from app.schemas.session import SessionResponse, TwoFactorRequiredResponse
from app.schemas.user import LoginRequest, RegisterRequest
from app.schemas.verification import ForgotPasswordRequest, ResetPasswordRequest
from app.services.auth import AuthService
from app.services.password_reset import PasswordResetService

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=SessionResponse, status_code=status.HTTP_201_CREATED)
async def register(
    body: RegisterRequest,
    request: Request,
    response: Response,
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> SessionResponse:
    return await service.register(
        name=body.name,
        email=body.email,
        password=body.password,
        terms_accepted=body.terms_accepted,
        marketing_opt_in=body.marketing_opt_in,
        request=request,
        response=response,
    )


@router.post("/login", response_model=SessionResponse | TwoFactorRequiredResponse)
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> SessionResponse | TwoFactorRequiredResponse:
    return await service.login(body.email, body.password, request, response)


@router.post("/refresh", response_model=SessionResponse)
async def refresh(
    request: Request,
    response: Response,
    _: Annotated[None, Depends(verify_cookie_csrf)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> SessionResponse:
    return await service.refresh(request, response)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    response: Response,
    _: Annotated[None, Depends(verify_cookie_csrf)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> None:
    await service.logout(request, response)


@router.post("/logout-all", status_code=status.HTTP_204_NO_CONTENT)
async def logout_all(
    user: Annotated[User, Depends(get_current_user)],
    request: Request,
    response: Response,
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> None:
    await service.logout_all(user, request, response)


@router.post("/password/forgot", response_model=MessageResponse)
async def forgot_password(
    body: ForgotPasswordRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    service: Annotated[PasswordResetService, Depends(get_password_reset_service)],
) -> MessageResponse:
    await service.forgot_password(body.email, request, background_tasks)
    return MessageResponse(message="If an account exists, a reset link has been sent.")


@router.post("/password/reset", response_model=MessageResponse)
async def reset_password(
    body: ResetPasswordRequest,
    request: Request,
    service: Annotated[PasswordResetService, Depends(get_password_reset_service)],
) -> MessageResponse:
    await service.reset_password(body.token, body.password, request)
    return MessageResponse(message="Password updated successfully.")
