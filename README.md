# solai_server

FastAPI backend for [SolAI](https://solai.shop) (Digisi Rwanda). Implements the typed service contracts from `solai_web` — draft sessions, AI listing generation, phone-OTP shop creation, publish, share, seller dashboard, and buyer checkout.

## Stack

- FastAPI + async SQLAlchemy 2.0 + asyncpg (Postgres + pgvector)
- Redis (rate limits, SSE pub/sub, checkout TTL, Arq broker)
- Arq workers (generation + publish jobs)
- Cloudflare R2 / MinIO (S3-compatible image storage)

## Quick start

```bash
make api        # infra + deps + migrations + API (:8000) + Arq worker, hot reload
make api-only   # same, infra already running
make help       # every command
```

Production (Docker / Render) runs `scripts/start.sh`: migrations, then gunicorn
(`gunicorn.conf.py`) and the Arq worker in one container (`PROCESS_ROLE=all`,
or `api` / `worker` to split them). Deploy with `render.yaml` as a Render Blueprint.

## Local development (manual steps)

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
| M2 AI generation pipeline | Done — live Gemini/Claude/GPT-5.x/Flux/Digital Umuganda adapters behind `AI_PROVIDER_MODE=live` (default `fake`, zero-cost) |
| M3 Payout / account creation | Done — live Africa's Talking/Twilio OTP behind `OTP_PROVIDER_MODE=live`; live pawaPay/Flutterwave name-enquiry behind `PAYMENT_PROVIDER_MODE=live` |
| M4 Publish + Share | Done |
| M5 Dashboard / ledger | Done |
| M6 Buyer purchase path | Done (MoMo collections/disbursements intentionally still fake — see Non-goals below; Redis checkout TTL 30m) |
| M7 Hardening | Done — durable Arq jobs (generation/publish no longer inline-only), pgvector price retrieval, startup secrets validation for live-mode credentials, production Dockerfile (multi-stage/non-root/gunicorn/healthcheck), SSE concurrency smoke test |

### Follow-up round (explicitly out of scope so far)

- Buyer-side live payment collection/disbursement — checkout stays on the in-memory fake provider even with `PAYMENT_PROVIDER_MODE=live` (see `app/payments/routing.py`'s docstring for why this is a deliberate scope boundary, not an oversight).
- Dashboard analytics/KPI polish beyond what's already implemented.
- Admin/ops console (`(console)` route group in `solai_web`) — non-goal per the build prompt.
- Returning-seller "Sign in" flow — unwired UI stub on the frontend, not exercised by the current flow.

## Local development with live providers

Set `AI_PROVIDER_MODE=live` / `OTP_PROVIDER_MODE=live` / `PAYMENT_PROVIDER_MODE=live` in `.env` (never commit real keys) along with the corresponding `GEMINI_API_KEY` / `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` / `FLUX_API_KEY` / `AFRICAS_TALKING_*` / `TWILIO_*` / `PAWAPAY_API_TOKEN` / `FLUTTERWAVE_SECRET_KEY` values — see `.env.example` for the full list. `validate_secrets()` refuses to boot in production if a mode is set to `live` without its required credentials.

For durable background jobs instead of inline `asyncio.create_task`, set `GENERATION_INLINE=false` and run a worker process alongside the API:

```bash
uv run arq app.workers.settings.WorkerSettings
```

## Contract source of truth

Do not re-derive field names. Mirror TypeScript interfaces in `solai_web/src/types/*.ts` and Zod schemas in `solai_web/src/lib/schemas/`.
