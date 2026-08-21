# Arq worker settings — run as a separate deployed process from the API
# (`uv run arq app.workers.settings.WorkerSettings`), never in-process, so a
# slow AI provider call can never consume API request-handling capacity.
from arq import cron
from arq.connections import RedisSettings

from app.core.settings import get_settings
from app.workers.cleanup import arq_purge_expired_drafts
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
    # assumed default — confirm before public launch (§10: anonymous draft
    # retention). 03:17 rather than the top of the hour, so this doesn't
    # line up with every other service's midnight/hourly cron.
    cron_jobs = [
        cron(arq_purge_expired_drafts, hour=3, minute=17),
    ]
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    max_jobs = 10
