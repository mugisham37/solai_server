from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel


class AuditEventResponse(BaseModel):
    id: UUID
    action: str
    tone: str
    actor_type: str
    metadata: dict[str, Any]
    created_at: datetime


class PaginatedAuditResponse(BaseModel):
    items: list[AuditEventResponse]
    total: int
    limit: int
    offset: int
