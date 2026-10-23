# Production gunicorn config (used by scripts/start.sh). Every value can be
# overridden through the environment so Render plan changes need no code edit.
import multiprocessing
import os

bind = f"0.0.0.0:{os.getenv('PORT', '8000')}"
worker_class = "uvicorn_worker.UvicornWorker"

# Async workers are I/O bound, so a couple per core is plenty. Capped because
# each worker opens its own DB pool (DB_POOL_SIZE + DB_MAX_OVERFLOW).
workers = int(os.getenv("WEB_CONCURRENCY", min(multiprocessing.cpu_count() * 2, 4)))

# Generation SSE streams stay open for minutes; the UvicornWorker heartbeat is
# what this timeout guards, not request duration, so it can stay modest.
timeout = int(os.getenv("GUNICORN_TIMEOUT", "120"))
# Lets an in-flight publish/generation drain (see app.main lifespan) on deploy.
graceful_timeout = int(os.getenv("GUNICORN_GRACEFUL_TIMEOUT", "30"))
# Above Render's load balancer idle timeout, so it never reuses a closed socket.
keepalive = int(os.getenv("GUNICORN_KEEPALIVE", "75"))

# Recycle workers periodically to cap slow memory growth; jitter avoids
# restarting them all at once.
max_requests = int(os.getenv("GUNICORN_MAX_REQUESTS", "2000"))
max_requests_jitter = int(os.getenv("GUNICORN_MAX_REQUESTS_JITTER", "200"))

# Render terminates TLS at its proxy; trust its X-Forwarded-* headers.
forwarded_allow_ips = "*"

accesslog = "-"
errorlog = "-"
loglevel = os.getenv("LOG_LEVEL", "info")
