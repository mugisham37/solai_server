from __future__ import annotations

import os

# Configure environment before importing application modules.
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("DEBUG", "true")
os.environ.setdefault(
    "DATABASE_URL",
    os.getenv("DATABASE_URL", "postgresql+asyncpg://solai:solai@localhost:5432/solai_test"),
)
os.environ.setdefault("REDIS_URL", os.getenv("REDIS_URL", "redis://localhost:6379/1"))

from collections.abc import AsyncGenerator, Generator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.db.base import Base
from app.db.session import (
    close_redis,
    close_session_factory,
    get_redis,
    init_redis,
    init_session_factory,
)
from app.main import create_app

TEST_DATABASE_URL = os.environ["DATABASE_URL"]
TEST_REDIS_URL = os.environ["REDIS_URL"]


@pytest.fixture(scope="session", autouse=True)
def _configure_env() -> Generator[None, None, None]:
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest_asyncio.fixture
async def engine():
    engine = create_async_engine(TEST_DATABASE_URL, pool_pre_ping=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def session_factory(engine):
    factory = async_sessionmaker(engine, expire_on_commit=False)
    init_session_factory(TEST_DATABASE_URL)
    await init_redis(TEST_REDIS_URL)
    yield factory
    await close_redis()
    await close_session_factory()


@pytest_asyncio.fixture
async def db_session(session_factory) -> AsyncGenerator[AsyncSession, None]:
    async with session_factory() as session:
        yield session
        await session.rollback()


@pytest_asyncio.fixture
async def client(
    session_factory, monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[AsyncClient, None]:
    monkeypatch.setattr("app.db.session.get_session_factory", lambda: session_factory)
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest_asyncio.fixture(autouse=True)
async def clean_redis() -> AsyncGenerator[None, None]:
    await init_redis(TEST_REDIS_URL)
    redis = get_redis()
    await redis.flushdb()
    yield
    await redis.flushdb()
