# Arq worker settings — run as a separate deployed process from the API
# (`uv run arq app.workers.settings.WorkerSettings`), never in-process, so a
# slow AI provider call can never consume API request-handling capacity.
from arq.connections import RedisSettings

from app.core.settings import get_settings
from app.workers.jobs import (
    arq_run_generation_analyse_job,
    arq_run_generation_scenes_job,
    arq_run_publish_job,
)


class WorkerSettings:
    functions = [
        arq_run_generation_analyse_job,
        arq_run_generation_scenes_job,
        arq_run_publish_job,
    ]
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    max_jobs = 10
