from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Annotated

from arq import ArqRedis
from fastapi import Cookie, Depends, Header, Request
from redis.asyncio import Redis
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.db import get_session_factory
from app.core.errors import UnauthorizedError
from app.core.security import hash_token
from app.core.settings import Settings, get_settings
from app.models.shop import ShopSessionRow
from app.repositories.draft import DraftRepository
from app.services.draft import DraftService
from app.storage.s3 import S3StorageClient


async def get_db_session() -> AsyncIterator[AsyncSession]:
    factory: async_sessionmaker[AsyncSession] = get_session_factory()
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


# FastAPI's default dependency scope ("request") runs a yield-dependency's
# teardown — here, the commit — *after* the response has already been sent
# to the client. Over a kept-alive connection (the default for virtually
# every real HTTP client, including the Next.js BFF's own fetch) a caller
# can receive a 200 and fire its very next request before that commit lands,
# and read stale (pre-write) state. scope="function" ends the dependency
# before the response is sent instead. Every place that injects a DB
# session must use this same annotation — mixing scopes for the same
# underlying dependency gets each call site its own separate session/
# transaction instead of one shared per-request session.
_DbSessionDep = Annotated[AsyncSession, Depends(get_db_session, scope="function")]


def get_storage(settings: Annotated[Settings, Depends(get_settings)]) -> S3StorageClient:
    return S3StorageClient(settings)


def get_redis(request: Request) -> Redis:
    return request.app.state.redis


def get_arq_pool(request: Request) -> ArqRedis | None:
    """None when generation_inline is True — no pool is created in that mode."""
    return getattr(request.app.state, "arq_pool", None)


def get_draft_service(
    session: _DbSessionDep,
    storage: Annotated[S3StorageClient, Depends(get_storage)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> DraftService:
    return DraftService(DraftRepository(session), storage, settings)


def extract_draft_token(
    request: Request,
    settings: Settings,
    cookie_token: str | None,
    header_token: str | None,
) -> str:
    if header_token:
        return header_token
    if cookie_token:
        return cookie_token
    return request.cookies.get(settings.draft_cookie_name, "")


async def get_draft_session_token(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    solai_draft_token: Annotated[str | None, Cookie(alias="solai_draft_token")] = None,
    x_solai_draft_token: Annotated[str | None, Header(alias="X-Solai-Draft-Token")] = None,
) -> str:
    return extract_draft_token(request, settings, solai_draft_token, x_solai_draft_token)


async def get_shop_id(
    request: Request,
    session: _DbSessionDep,
    solai_shop_session: Annotated[str | None, Cookie(alias="solai_shop_session")] = None,
    x_solai_shop_session: Annotated[str | None, Header(alias="X-Solai-Shop-Session")] = None,
) -> str:
    token = x_solai_shop_session or solai_shop_session or request.cookies.get(
        "solai_shop_session", ""
    )
    if not token:
        raise UnauthorizedError("Missing shop session")
    row = (
        await session.execute(
            select(ShopSessionRow).where(
                ShopSessionRow.token_hash == hash_token(token),
                ShopSessionRow.revoked_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise UnauthorizedError("Invalid shop session")
    expires = row.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if expires < datetime.now(timezone.utc):
        raise UnauthorizedError("Shop session expired")
    # Defense-in-depth: scope Postgres RLS to this shop for the request.
    await session.execute(
        text("SELECT set_config('app.shop_id', :sid, true)"), {"sid": row.shop_id}
    )
    return row.shop_id


DbSession = _DbSessionDep
DraftSvc = Annotated[DraftService, Depends(get_draft_service)]
DraftToken = Annotated[str, Depends(get_draft_session_token)]
ShopId = Annotated[str, Depends(get_shop_id)]
AppSettings = Annotated[Settings, Depends(get_settings)]
RedisDep = Annotated[Redis, Depends(get_redis)]
ArqPool = Annotated[ArqRedis | None, Depends(get_arq_pool)]
