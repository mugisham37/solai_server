"""Env defaults shared by every integration test file.

pytest imports a directory's conftest.py before any test module in that
directory, so these os.environ.setdefault() calls are guaranteed to run
first — unlike relying on each test file's own setdefault block, whose
effective order depended on file collection order. Each test file still
sets its own REDIS_URL (a distinct logical DB per file) and any test-
specific overrides (e.g. PAYMENT_WEBHOOK_SECRET) — those genuinely vary
per file and stay there.
"""

from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET_KEY", "test-secret-key-16-chars")
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://solai:solai@localhost:5433/solai",
)
os.environ.setdefault("S3_ENDPOINT_URL", "http://localhost:9000")
os.environ.setdefault("S3_ACCESS_KEY_ID", "solai")
os.environ.setdefault("S3_SECRET_ACCESS_KEY", "solai_secret")
os.environ.setdefault("S3_BUCKET", "solai-drafts")
os.environ.setdefault("S3_PUBLIC_BASE_URL", "http://localhost:9000/solai-drafts")
