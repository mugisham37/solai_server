from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.two_factor import (
    RecoveryCode,
    TwoFactorMethod,
    TwoFactorMethodStatus,
    TwoFactorMethodType,
)


class TwoFactorRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_method(self, method: TwoFactorMethod) -> TwoFactorMethod:
        self.session.add(method)
        await self.session.flush()
        return method

    async def get_method(self, method_id: UUID, user_id: UUID) -> TwoFactorMethod | None:
        stmt = select(TwoFactorMethod).where(
            TwoFactorMethod.id == method_id, TwoFactorMethod.user_id == user_id
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_active_methods(self, user_id: UUID) -> list[TwoFactorMethod]:
        stmt = select(TwoFactorMethod).where(
            TwoFactorMethod.user_id == user_id,
            TwoFactorMethod.status == TwoFactorMethodStatus.active,
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_pending_method(
        self, user_id: UUID, method_type: TwoFactorMethodType
    ) -> TwoFactorMethod | None:
        stmt = (
            select(TwoFactorMethod)
            .where(
                TwoFactorMethod.user_id == user_id,
                TwoFactorMethod.method_type == method_type,
                TwoFactorMethod.status == TwoFactorMethodStatus.pending,
            )
            .order_by(TwoFactorMethod.created_at.desc())
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def disable_method(self, method: TwoFactorMethod) -> None:
        method.status = TwoFactorMethodStatus.disabled
        method.disabled_at = datetime.now(UTC)
        await self.session.flush()

    async def activate_method(self, method: TwoFactorMethod) -> None:
        method.status = TwoFactorMethodStatus.active
        method.confirmed_at = datetime.now(UTC)
        await self.session.flush()

    async def create_recovery_codes(self, codes: list[RecoveryCode]) -> list[RecoveryCode]:
        self.session.add_all(codes)
        await self.session.flush()
        return codes

    async def invalidate_recovery_batches(self, user_id: UUID, batch_id: UUID) -> None:
        await self.session.execute(
            update(RecoveryCode)
            .where(RecoveryCode.user_id == user_id, RecoveryCode.batch_id != batch_id)
            .values(used_at=datetime.now(UTC))
        )

    async def count_unused_recovery_codes(self, user_id: UUID) -> int:
        stmt = (
            select(func.count())
            .select_from(RecoveryCode)
            .where(RecoveryCode.user_id == user_id, RecoveryCode.used_at.is_(None))
        )
        result = await self.session.execute(stmt)
        return int(result.scalar_one())

    async def find_unused_recovery_code(self, user_id: UUID) -> list[RecoveryCode]:
        stmt = select(RecoveryCode).where(
            RecoveryCode.user_id == user_id, RecoveryCode.used_at.is_(None)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def mark_recovery_used(self, code: RecoveryCode) -> None:
        code.used_at = datetime.now(UTC)
        await self.session.flush()
