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

    async def get_by_id(self, draft_id: str) -> DraftRow | None:
        return await self._session.get(DraftRow, draft_id)

    async def get_by_id_and_token_hash(
        self, draft_id: str, token_hash: str
    ) -> DraftRow | None:
        stmt = select(DraftRow).where(
            DraftRow.id == draft_id,
            DraftRow.session_token_hash == token_hash,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def save(self, row: DraftRow) -> DraftRow:
        await self._session.flush()
        return row
