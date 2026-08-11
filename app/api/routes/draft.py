from fastapi import APIRouter, Query, Response, status

from app.api.deps import AppSettings, DraftSvc, DraftToken
from app.core.errors import AppError, NotFoundError, UnauthorizedError, ValidationAppError
from app.schemas.draft import (
    CreateDraftResponse,
    DraftResponse,
    ErrorResponse,
    OkResponse,
    PutDraftRequest,
    UploadUrlRequest,
    UploadUrlResponse,
)

router = APIRouter(prefix="/v1/draft", tags=["draft"])


def _http_for(exc: AppError) -> int:
    if isinstance(exc, NotFoundError):
        return status.HTTP_404_NOT_FOUND
    if isinstance(exc, UnauthorizedError):
        return status.HTTP_401_UNAUTHORIZED
    if isinstance(exc, ValidationAppError):
        return status.HTTP_400_BAD_REQUEST
    return status.HTTP_400_BAD_REQUEST


@router.post(
    "",
    response_model=CreateDraftResponse,
    responses={400: {"model": ErrorResponse}},
)
async def create_draft(
    response: Response,
    service: DraftSvc,
    settings: AppSettings,
    hint: str | None = Query(default=None),
) -> CreateDraftResponse:
    draft_id, raw_token, _draft = await service.create_draft(hint=hint)
    response.set_cookie(
        key=settings.draft_cookie_name,
        value=raw_token,
        httponly=True,
        samesite="lax",
        path="/",
        max_age=settings.draft_cookie_max_age_seconds,
        secure=settings.is_production,
    )
    # Expose token so Next.js server actions can store/forward it when Set-Cookie
    # cannot be shared across origins in local split-port setups.
    response.headers["X-Solai-Draft-Token"] = raw_token
    return CreateDraftResponse(draftId=draft_id)


@router.get(
    "",
    response_model=DraftResponse,
    responses={400: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
async def get_draft_by_query(
    service: DraftSvc,
    token: DraftToken,
    draftId: str | None = Query(default=None),
) -> DraftResponse:
    if not draftId:
        raise ValidationAppError("Missing draftId", code="missing_draft_id")
    draft = await service.get_draft(draftId, session_token=token)
    return DraftResponse(draft=draft)


@router.get(
    "/{draft_id}",
    response_model=DraftResponse,
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
async def get_draft(
    draft_id: str,
    service: DraftSvc,
    token: DraftToken,
) -> DraftResponse:
    draft = await service.get_draft(draft_id, session_token=token)
    return DraftResponse(draft=draft)


@router.put(
    "/{draft_id}",
    response_model=OkResponse,
    responses={400: {"model": ErrorResponse}, 401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
async def put_draft(
    draft_id: str,
    body: PutDraftRequest,
    service: DraftSvc,
    token: DraftToken,
) -> OkResponse:
    await service.put_draft(draft_id, body.draft, session_token=token)
    return OkResponse()


@router.post(
    "/{draft_id}/upload-url",
    response_model=UploadUrlResponse,
    responses={400: {"model": ErrorResponse}, 401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
async def create_upload_url(
    draft_id: str,
    body: UploadUrlRequest,
    service: DraftSvc,
    token: DraftToken,
) -> UploadUrlResponse:
    return await service.create_upload_url(
        draft_id,
        session_token=token,
        file_name=body.fileName,
        content_type=body.contentType,
        file_size=body.fileSize,
    )


# Re-export helper for exception handler registration.
__all__ = ["router", "_http_for"]
