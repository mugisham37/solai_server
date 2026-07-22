from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit import AuditLog


class AuditRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, event: AuditLog) -> AuditLog:
        self.session.add(event)
        await self.session.flush()
        return event

    async def list_for_workspace(
        self, workspace_id: UUID, limit: int, offset: int
    ) -> tuple[list[AuditLog], int]:
        count_stmt = (
            select(func.count()).select_from(AuditLog).where(AuditLog.workspace_id == workspace_id)
        )
        count_result = await self.session.execute(count_stmt)
        total = int(count_result.scalar_one())

        stmt = (
            select(AuditLog)
            .where(AuditLog.workspace_id == workspace_id)
            .order_by(AuditLog.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all()), total
