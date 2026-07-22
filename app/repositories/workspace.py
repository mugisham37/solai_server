from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.workspace import MembershipStatus, Workspace, WorkspaceMembership


class WorkspaceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_workspace(self, workspace: Workspace) -> Workspace:
        self.session.add(workspace)
        await self.session.flush()
        return workspace

    async def create_membership(self, membership: WorkspaceMembership) -> WorkspaceMembership:
        self.session.add(membership)
        await self.session.flush()
        return membership

    async def get_membership_for_user(self, user_id: UUID) -> WorkspaceMembership | None:
        stmt = select(WorkspaceMembership).where(
            WorkspaceMembership.user_id == user_id,
            WorkspaceMembership.status == MembershipStatus.active,
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_workspace(self, workspace_id: UUID) -> Workspace | None:
        return await self.session.get(Workspace, workspace_id)

    async def list_memberships(self, user_id: UUID) -> list[WorkspaceMembership]:
        stmt = select(WorkspaceMembership).where(
            WorkspaceMembership.user_id == user_id,
            WorkspaceMembership.status == MembershipStatus.active,
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def count_members(self, workspace_id: UUID) -> int:
        stmt = (
            select(func.count())
            .select_from(WorkspaceMembership)
            .where(
                WorkspaceMembership.workspace_id == workspace_id,
                WorkspaceMembership.status == MembershipStatus.active,
            )
        )
        result = await self.session.execute(stmt)
        return int(result.scalar_one())
