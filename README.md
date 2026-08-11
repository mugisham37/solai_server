# solai_server

FastAPI backend for [SolAI](https://solai.shop) (Digisi Rwanda). Implements the typed service contracts from `solai_web` — draft sessions, AI listing generation, phone-OTP shop creation, publish, share, seller dashboard, and buyer checkout.

## Stack

- FastAPI + async SQLAlchemy 2.0 + asyncpg (Postgres + pgvector)
- Redis (rate limits, SSE pub/sub, checkout TTL, Arq broker)
- Arq workers (generation + publish jobs)
- Cloudflare R2 / MinIO (S3-compatible image storage)

## Local development

```bash
# Start infra (Postgres host :5433, Redis host :6380, MinIO :9000)
docker compose -f docker/docker-compose.yml up -d postgres redis minio minio-init

# Install
uv sync --extra dev

# Migrate
uv run alembic upgrade head

# API
uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 8000

# Worker (from M2 onward)
uv run arq app.workers.settings.WorkerSettings
```

API docs: http://localhost:8000/docs  
Health: http://localhost:8000/health

## Milestone status

| Milestone | Status |
|-----------|--------|
| M1 Skeleton + draft session | Done |
| M2 AI generation pipeline | Done (fake providers; live adapters next) |
| M3 Payout / account creation | Done (fake OTP + name enquiry) |
| M4 Publish + Share | Done |
| M5 Dashboard / ledger | Done |
| M6 Buyer purchase path | Done (fake MoMo; Redis checkout TTL 30m) |
| M7 Hardening | Pending |

## Contract source of truth

Do not re-derive field names. Mirror TypeScript interfaces in `solai_web/src/types/*.ts` and Zod schemas in `solai_web/src/lib/schemas/`.
