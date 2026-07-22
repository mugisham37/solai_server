from __future__ import annotations

from uuid import UUID

from app.schemas.audit import AuditEventResponse, PaginatedAuditResponse
from app.services.base import ServiceBase


class AuditService(ServiceBase):
    async def list_audit(
        self, workspace_id: UUID, limit: int, offset: int
    ) -> PaginatedAuditResponse:
        events, total = await self.audit.list_for_workspace(workspace_id, limit, offset)
        return PaginatedAuditResponse(
            items=[
                AuditEventResponse(
                    id=e.id,
                    action=e.action,
                    tone=e.tone.value,
                    actor_type=e.actor_type.value,
                    metadata=e.metadata_,
                    created_at=e.created_at,
                )
                for e in events
            ],
            total=total,
            limit=limit,
            offset=offset,
        )
