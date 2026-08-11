# Arq worker settings — jobs registered from M2 onward.
from arq.connections import RedisSettings

from app.core.settings import get_settings


class WorkerSettings:
    functions: list = []
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    max_jobs = 10
