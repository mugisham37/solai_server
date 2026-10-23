#!/usr/bin/env bash
# Run the full local backend with one command (`make api`): infra, deps,
# migrations, then the API and Arq worker side by side, both hot-reloading.
# Ctrl+C stops everything. Pass --no-infra to skip docker compose.
set -euo pipefail

cd "$(dirname "$0")/.."

if [[ ! -f .env ]]; then
  echo "==> No .env found; creating one from .env.example"
  cp .env.example .env
fi

if [[ "${1:-}" != "--no-infra" ]]; then
  # Fail early with a clear message if another project's containers hold our
  # host ports (override with SOLAI_PG_PORT / SOLAI_REDIS_PORT / SOLAI_MINIO_PORT
  # and point DATABASE_URL / REDIS_URL / S3_* in .env at the new ports).
  for port in "${SOLAI_PG_PORT:-5433}" "${SOLAI_REDIS_PORT:-6380}" "${SOLAI_MINIO_PORT:-9000}"; do
    owner=$(docker ps --filter "publish=$port" --format '{{.Names}}' | grep -v '^docker-' || true)
    if [[ -n "$owner" ]]; then
      echo "!! Port $port is already used by container '$owner' (another project)." >&2
      echo "   Stop it (docker stop $owner) or override the SOLAI_*_PORT variables." >&2
      exit 1
    fi
  done

  echo "==> Starting infra (postgres, redis, minio)"
  docker compose -f docker/docker-compose.yml up -d --wait postgres redis minio
  docker compose -f docker/docker-compose.yml up minio-init
fi

echo "==> Syncing dependencies"
uv sync --extra dev --quiet

echo "==> Applying migrations"
uv run alembic upgrade head

# The worker below runs the generation/publish jobs, so the API queues them to
# Redis instead of running them inline. Env vars take priority over .env.
export GENERATION_INLINE=false

pids=()
cleanup() {
  trap - EXIT INT TERM HUP
  echo
  echo "==> Stopping API and worker"
  kill -TERM "${pids[@]}" 2>/dev/null || true
  wait "${pids[@]}" 2>/dev/null || true
}
trap cleanup EXIT INT TERM HUP

# Output goes through process substitution rather than a pipe so $! is the
# real process (uv forwards signals to uvicorn/arq), not the sed log prefixer.
echo "==> Starting API on http://localhost:8000 (docs: /docs)"
uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 8000 \
  > >(sed -u 's/^/[api]    /') 2>&1 &
pids+=($!)

echo "==> Starting Arq worker (reloads on changes in app/)"
uv run arq app.workers.settings.WorkerSettings --watch app \
  > >(sed -u 's/^/[worker] /') 2>&1 &
pids+=($!)

# Exit (and stop the other process) as soon as either one dies.
wait -n "${pids[@]}"
