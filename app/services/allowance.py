from datetime import date, datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ValidationAppError
from app.core.security import new_id
from app.core.settings import Settings
from app.models.generation import GenerationAllowanceEventRow


class AllowanceService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings

    async def remaining(self, subject_key: str, *, day: date | None = None) -> int:
        day = day or datetime.now(timezone.utc).date()
        stmt = select(func.coalesce(func.sum(GenerationAllowanceEventRow.delta), 0)).where(
            GenerationAllowanceEventRow.subject_key == subject_key,
            GenerationAllowanceEventRow.day == day,
        )
        used = int((await self._session.execute(stmt)).scalar_one())
        # Charges are negative deltas; remaining = daily quota + sum(deltas)
        return max(0, self._settings.generation_allowance_per_day + used)

    async def charge(
        self,
        subject_key: str,
        *,
        job_id: str,
        idempotency_key: str,
        amount: int = 1,
    ) -> int:
        """Commit an allowance charge. Idempotent on idempotency_key. Returns remaining."""
        if amount <= 0:
            raise ValidationAppError("Charge amount must be positive")

        existing = await self._session.execute(
            select(GenerationAllowanceEventRow).where(
                GenerationAllowanceEventRow.idempotency_key == idempotency_key
            )
        )
        if existing.scalar_one_or_none() is not None:
            return await self.remaining(subject_key)

        remaining = await self.remaining(subject_key)
        if remaining < amount:
            raise ValidationAppError("Daily generation allowance exhausted", code="allowance_exhausted")

        row = GenerationAllowanceEventRow(
            id=new_id(),
            subject_key=subject_key,
            day=datetime.now(timezone.utc).date(),
            delta=-amount,
            reason="generation_charge",
            job_id=job_id,
            idempotency_key=idempotency_key,
        )
        self._session.add(row)
        await self._session.flush()
        return await self.remaining(subject_key)
