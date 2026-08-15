from collections.abc import Awaitable, Callable

from arq import ArqRedis
from fastapi import APIRouter
from pydantic import BaseModel, TypeAdapter

from app.api.deps import AppSettings, ArqPool, DbSession, DraftToken
from app.core.errors import UnauthorizedError
from app.core.security import hash_token
from app.core.settings import Settings
from app.core.tasks import spawn_background_task
from app.models.draft import DraftRow
from app.schemas.publish import (
    PublishStatus,
    SlugChangeResult,
    SlugCheckResult,
)
from app.services.publish import PublishService
from app.workers.jobs import run_publish_job

router = APIRouter(prefix="/v1/publish", tags=["publish"])

_status_adapter: TypeAdapter[PublishStatus] = TypeAdapter(PublishStatus)
_check_adapter: TypeAdapter[SlugCheckResult] = TypeAdapter(SlugCheckResult)
_change_adapter: TypeAdapter[SlugChangeResult] = TypeAdapter(SlugChangeResult)


class ChangeSlugBody(BaseModel):
    slug: str


async def _require_draft_access(session: DbSession, draft_id: str, token: str) -> DraftRow:
    row = await session.get(DraftRow, draft_id)
    if row is None or row.session_token_hash != hash_token(token):
        raise UnauthorizedError("Draft session does not own this draft")
    return row


def _make_dispatch(
    settings: Settings, arq_pool: ArqRedis | None
) -> Callable[[str], Awaitable[None]]:
    async def dispatch(job_id: str) -> None:
        if settings.generation_inline or arq_pool is None:
            spawn_background_task(run_publish_job(job_id), name=f"publish:{job_id}")
        else:
            await arq_pool.enqueue_job("arq_run_publish_job", job_id)

    return dispatch


@router.post("/{draft_id}/start")
async def start_publish(
    draft_id: str,
    session: DbSession,
    token: DraftToken,
    settings: AppSettings,
    arq_pool: ArqPool,
) -> PublishStatus:
    await _require_draft_access(session, draft_id, token)
    status = await PublishService(session).start_publish(
        draft_id, _make_dispatch(settings, arq_pool)
    )
    return _status_adapter.validate_python(status.model_dump(mode="json"))


@router.get("/{draft_id}/status")
async def get_publish_status(
    draft_id: str,
    session: DbSession,
    token: DraftToken,
) -> PublishStatus:
    await _require_draft_access(session, draft_id, token)
    status = await PublishService(session).get_publish_status(draft_id)
    return _status_adapter.validate_python(status.model_dump(mode="json"))


@router.get("/{draft_id}/slug")
async def check_slug(
    draft_id: str,
    slug: str,
    session: DbSession,
    token: DraftToken,
) -> SlugCheckResult:
    await _require_draft_access(session, draft_id, token)
    result = await PublishService(session).check_slug(draft_id, slug)
    return _check_adapter.validate_python(result.model_dump(mode="json"))


@router.post("/{draft_id}/slug")
async def change_slug(
    draft_id: str,
    body: ChangeSlugBody,
    session: DbSession,
    token: DraftToken,
) -> SlugChangeResult:
    await _require_draft_access(session, draft_id, token)
    result = await PublishService(session).change_slug(draft_id, body.slug)
    return _change_adapter.validate_python(result.model_dump(mode="json"))


@router.get("/resolve/{slug}")
async def resolve_slug(slug: str, session: DbSession) -> dict[str, str | None]:
    current = await PublishService(session).resolve_slug(slug)
    return {"slug": current}
