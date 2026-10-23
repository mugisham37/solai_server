#!/usr/bin/env bash
# Production entrypoint (Docker / Render).
#
#   PROCESS_ROLE=all     (default) migrations + API + Arq worker in one container
#   PROCESS_ROLE=api     migrations + API only
#   PROCESS_ROLE=worker  Arq worker only
#
# SIGTERM from the platform is forwarded to every child so in-flight jobs and
# requests drain before the container exits.
set -euo pipefail

cd "$(dirname "$0")/.."

ROLE="${PROCESS_ROLE:-all}"

run_migrations() {
  if [[ "${RUN_MIGRATIONS:-true}" == "true" ]]; then
    echo "==> Applying migrations"
    alembic upgrade head
  fi
}

case "$ROLE" in
  api)
    run_migrations
    exec gunicorn app.main:app -c gunicorn.conf.py
    ;;
  worker)
    exec arq app.workers.settings.WorkerSettings
    ;;
  all)
    run_migrations
    # Queue jobs for the worker running next to us instead of running them
    # inside the web process.
    export GENERATION_INLINE="${GENERATION_INLINE:-false}"

    gunicorn app.main:app -c gunicorn.conf.py &
    api_pid=$!
    arq app.workers.settings.WorkerSettings &
    worker_pid=$!

    shutdown() {
      trap - TERM INT
      echo "==> Shutting down API and worker"
      kill -TERM "$api_pid" "$worker_pid" 2>/dev/null || true
      wait "$api_pid" "$worker_pid" 2>/dev/null || true
    }
    trap 'shutdown; exit 0' TERM INT

    # If either process dies, stop the other and exit non-zero so the
    # platform restarts the container instead of serving half a backend.
    set +e
    wait -n "$api_pid" "$worker_pid"
    status=$?
    set -e
    echo "==> A process exited (status $status); stopping the container"
    shutdown
    exit "$status"
    ;;
  *)
    echo "Unknown PROCESS_ROLE: $ROLE (expected all, api or worker)" >&2
    exit 2
    ;;
esac
