from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.draft import DraftRow


class DraftRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(self, row: DraftRow) -> DraftRow:
        self._session.add(row)
        await self._session.flush()
        return row

    async def list_expired_unclaimed(
        self, *, older_than: datetime, limit: int = 500
    ) -> list[DraftRow]:
        """Anonymous drafts never migrated to a shop, past the TTL a seller
        had to come back and finish account creation (§10: cleanup default)."""
        stmt = (
            select(DraftRow)
            .where(DraftRow.shop_id.is_(None), DraftRow.created_at < older_than)
            .limit(limit)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def delete(self, row: DraftRow) -> None:
        await self._session.delete(row)

    async def get_by_id(self, draft_id: str) -> DraftRow | None:
        return await self._session.get(DraftRow, draft_id)

    async def get_by_id_and_token_hash(self, draft_id: str, token_hash: str) -> DraftRow | None:
        stmt = select(DraftRow).where(
            DraftRow.id == draft_id,
            DraftRow.session_token_hash == token_hash,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def save(self, row: DraftRow) -> DraftRow:
        await self._session.flush()
        return row
