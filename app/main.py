from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from redis.asyncio import Redis

from app.api.routes import buyer as buyer_routes
from app.api.routes import dashboard as dashboard_routes
from app.api.routes import draft as draft_routes
from app.api.routes import generation as generation_routes
from app.api.routes import payout as payout_routes
from app.api.routes import publish as publish_routes
from app.api.routes import share as share_routes
from app.api.routes import webhooks as webhook_routes
from app.core.db import dispose_db, init_db
from app.core.errors import AppError
from app.core.logging import configure_logging, get_logger
from app.core.metrics import metrics_payload
from app.core.observability import configure_observability, instrument_fastapi
from app.core.secrets import validate_secrets
from app.core.settings import get_settings
from app.core.tasks import drain_background_tasks
from app.middleware.metrics import MetricsMiddleware
from app.middleware.rate_limit import RateLimitMiddleware
from app.middleware.request_id import RequestIdMiddleware
from app.storage.s3 import S3StorageClient
from app.workers.client import create_arq_pool

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(debug=settings.app_debug)
    validate_secrets(settings)
    configure_observability(settings)
    init_db(settings)

    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    app.state.redis = redis
    app.state.settings = settings

    arq_pool = None
    if not settings.generation_inline:
        arq_pool = await create_arq_pool(settings)
    app.state.arq_pool = arq_pool

    storage = S3StorageClient(settings)
    try:
        storage.ensure_bucket()
    except Exception as exc:  # noqa: BLE001 — local MinIO may not be up yet
        logger.warning("storage_bucket_ensure_failed", error=str(exc))

    app.state.storage = storage
    logger.info("app_started", env=settings.app_env)
    try:
        yield
    finally:
        # Inline jobs run in this process, so tearing the pools down while one
        # is mid-write is what produces half-published shops.
        await drain_background_tasks()
        if arq_pool is not None:
            await arq_pool.aclose()
        await redis.aclose()
        await dispose_db()
        logger.info("app_stopped")


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="SolAI Server",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs" if not settings.is_production else None,
        redoc_url=None,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Solai-Draft-Token", "X-Request-Id"],
    )
    app.add_middleware(RequestIdMiddleware)
    app.add_middleware(
        RateLimitMiddleware,
        limit=settings.buyer_rate_limit_per_minute,
        window_seconds=60,
    )
    app.add_middleware(MetricsMiddleware, enabled=settings.metrics_enabled)

    @app.exception_handler(AppError)
    async def app_error_handler(_request: Request, exc: AppError) -> JSONResponse:
        status = draft_routes._http_for(exc)
        return JSONResponse(
            status_code=status,
            content={"error": exc.message, "code": exc.code},
        )

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    if settings.metrics_enabled:

        @app.get("/metrics")
        async def metrics() -> Response:
            body, content_type = metrics_payload()
            return Response(content=body, media_type=content_type)

    app.include_router(draft_routes.router)
    app.include_router(generation_routes.router)
    app.include_router(payout_routes.router)
    app.include_router(publish_routes.router)
    app.include_router(share_routes.router)
    app.include_router(dashboard_routes.router)
    app.include_router(buyer_routes.router)
    app.include_router(webhook_routes.router)
    # Compatibility aliases matching the frontend mock paths (/api/draft...).
    app.include_router(draft_routes.router, prefix="/api", include_in_schema=False)

    instrument_fastapi(app, settings)
    return app


app = create_app()
