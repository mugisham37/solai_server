from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response, status

from app.api.deps import (
    get_auth_service,
    get_current_user,
    get_password_service,
    get_session_service,
)
from app.models.user import User
from app.schemas.common import MessageResponse
from app.schemas.session import ActiveSessionResponse
from app.schemas.user import PasswordChangeRequest, UserProfileResponse, UserProfileUpdateRequest
from app.services.auth import AuthService
from app.services.password import PasswordService
from app.services.session import SessionService

router = APIRouter(prefix="/sessions", tags=["sessions"])
users_router = APIRouter(prefix="/users", tags=["users"])


@router.get("", response_model=list[ActiveSessionResponse])
async def list_sessions(
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    service: Annotated[SessionService, Depends(get_session_service)],
) -> list[ActiveSessionResponse]:
    return await service.list_sessions(user, request)


@router.delete("/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_session(
    session_id: UUID,
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    service: Annotated[SessionService, Depends(get_session_service)],
) -> None:
    await service.revoke_session(user, session_id, request)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_other_sessions(
    request: Request,
    user: Annotated[User, Depends(get_current_user)],
    service: Annotated[SessionService, Depends(get_session_service)],
) -> None:
    await service.revoke_other_sessions(user, request)


@users_router.get("/me", response_model=UserProfileResponse)
async def get_me(
    user: Annotated[User, Depends(get_current_user)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> UserProfileResponse:
    return await service.get_profile(user)


@users_router.patch("/me", response_model=UserProfileResponse)
async def update_me(
    body: UserProfileUpdateRequest,
    user: Annotated[User, Depends(get_current_user)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> UserProfileResponse:
    return await service.update_profile(user, body.full_name)


@users_router.post("/me/onboarding/complete", response_model=UserProfileResponse)
async def complete_onboarding(
    user: Annotated[User, Depends(get_current_user)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> UserProfileResponse:
    return await service.complete_onboarding(user)


@users_router.post("/me/password", response_model=MessageResponse)
async def change_password(
    body: PasswordChangeRequest,
    request: Request,
    response: Response,
    user: Annotated[User, Depends(get_current_user)],
    service: Annotated[PasswordService, Depends(get_password_service)],
) -> MessageResponse:
    await service.change_password(user, body.current_password, body.new_password, request, response)
    return MessageResponse(message="Password changed successfully.")
