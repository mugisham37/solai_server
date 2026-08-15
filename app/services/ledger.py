"""Append-only ledger helpers."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import new_id
from app.models.order import LedgerEntryRow


async def append_ledger(
    session: AsyncSession,
    *,
    shop_id: str,
    entry_type: str,
    amount_minor: int,
    currency: str,
    idempotency_key: str,
    order_id: str | None = None,
    reference: str | None = None,
) -> tuple[LedgerEntryRow, bool]:
    """Returns (entry, created) — `created=False` means a call with this
    idempotency_key already landed (possibly just now, in a concurrent
    request that's since committed). Callers that also create a side-effect
    row alongside the ledger entry (e.g. a PayoutRow) must check `created`
    and skip that side effect when it's False, or they'll duplicate it even
    though this function itself never raised."""
    existing = (
        await session.execute(
            select(LedgerEntryRow).where(LedgerEntryRow.idempotency_key == idempotency_key)
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing, False

    row = LedgerEntryRow(
        id=new_id(),
        shop_id=shop_id,
        order_id=order_id,
        entry_type=entry_type,
        amount_minor=amount_minor,
        currency=currency,
        reference=reference,
        idempotency_key=idempotency_key,
    )
    session.add(row)
    await session.flush()
    return row, True


async def sum_ledger(
    session: AsyncSession,
    shop_id: str,
    *,
    entry_types: list[str],
) -> int:
    stmt = select(func.coalesce(func.sum(LedgerEntryRow.amount_minor), 0)).where(
        LedgerEntryRow.shop_id == shop_id,
        LedgerEntryRow.entry_type.in_(entry_types),
    )
    return int((await session.execute(stmt)).scalar_one())
