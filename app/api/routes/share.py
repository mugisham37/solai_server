from fastapi import APIRouter

from app.api.deps import DbSession, DraftToken
from app.core.errors import UnauthorizedError
from app.core.security import hash_token
from app.models.draft import DraftRow
from app.schemas.share import ChecklistState, SetChecklistRequest, ShareData
from app.services.share import ShareService

router = APIRouter(prefix="/v1/share", tags=["share"])


async def _require_draft_access(session: DbSession, draft_id: str, token: str) -> None:
    row = await session.get(DraftRow, draft_id)
    if row is None or row.session_token_hash != hash_token(token):
        raise UnauthorizedError("Draft session does not own this draft")


@router.get("/{draft_id}", response_model=ShareData)
async def get_share_data(
    draft_id: str,
    session: DbSession,
    token: DraftToken,
) -> ShareData:
    await _require_draft_access(session, draft_id, token)
    return await ShareService(session).get_share_data(draft_id)


@router.post("/{draft_id}/checklist", response_model=ChecklistState)
async def set_checklist_item(
    draft_id: str,
    body: SetChecklistRequest,
    session: DbSession,
    token: DraftToken,
) -> ChecklistState:
    await _require_draft_access(session, draft_id, token)
    return await ShareService(session).set_checklist_item(draft_id, body.id, body.checked)
