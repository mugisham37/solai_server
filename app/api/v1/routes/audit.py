from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_audit_service, get_current_workspace
from app.models.workspace import Workspace, WorkspaceMembership
from app.schemas.audit import PaginatedAuditResponse
from app.services.audit import AuditService

router = APIRouter(prefix="/audit", tags=["audit"])


@router.get("", response_model=PaginatedAuditResponse)
async def list_audit(
    workspace_ctx: Annotated[tuple[Workspace, WorkspaceMembership], Depends(get_current_workspace)],
    service: Annotated[AuditService, Depends(get_audit_service)],
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> PaginatedAuditResponse:
    workspace, _ = workspace_ctx
    return await service.list_audit(workspace.id, limit, offset)
