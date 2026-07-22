# SolAI Backend

Production-ready FastAPI authentication and authorization foundation for the SolAI platform.

## Prerequisites

- Python 3.12+
- [uv](https://docs.astral.sh/uv/)
- Docker and Docker Compose

## Quick start

```bash
cd solai_server
cp .env.example .env
python scripts/generate_dev_keys.py >> .env
docker compose -f docker/docker-compose.yml -f docker/docker-compose.override.yml up --build
```

API docs: http://localhost:8000/docs

Mailhog UI: http://localhost:8025

## Local development (without Docker)

```bash
uv venv
source .venv/bin/activate
uv pip install -e ".[dev]"
cp .env.example .env
python scripts/generate_dev_keys.py >> .env
# Start Postgres + Redis locally, then:
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

## Tests

```bash
export DATABASE_URL=postgresql+asyncpg://solai:solai@localhost:5432/solai_test
export REDIS_URL=redis://localhost:6379/1
pytest
```

## Environment variables

See `.env.example` for all settings. Important groups:

- `DATABASE_URL`, `REDIS_URL`
- `JWT_PRIVATE_KEY_PEM`, `JWT_PUBLIC_KEY_PEM`, `JWT_KID`
- `FIELD_ENCRYPTION_KEY`
- `CORS_ORIGINS`, `FRONTEND_URL`
- `EMAIL_PROVIDER` (`console`, `smtp`, `resend`)
- `SMS_PROVIDER` (`console`, `africas_talking`)
- `REFRESH_COOKIE_SAMESITE` — use `none` with `Secure` for cross-domain API/frontend

## Key generation

```bash
python scripts/generate_dev_keys.py
```

For JWT key rotation, set `JWT_PREVIOUS_PUBLIC_KEY_PEM` and `JWT_PREVIOUS_KID` alongside the current key pair.

## Migrations

Local Docker runs migrations on startup. In staging/production, run migrations as an explicit deploy step:

```bash
alembic upgrade head
```

## API surface

All routes are under `/api/v1`:

- Auth: register, login, refresh, logout, password reset
- Email verification, 2FA setup/challenge, sessions, profile, audit log
- Health: `/api/v1/health`, `/api/v1/health/ready`

## Security notes

- Access tokens are short-lived JWTs returned in JSON only
- Refresh tokens are httpOnly cookies scoped to `/api/v1/auth`
- Refresh token rotation with family reuse detection
- Rate limiting and progressive lockout on abuse-prone endpoints
