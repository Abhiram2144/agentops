from arq import ArqRedis, create_pool
from arq.connections import RedisSettings

from app.core.config import settings


def _redis_settings() -> RedisSettings:
    return RedisSettings.from_dsn(settings.redis_url)


async def enqueue_triage(ticket_id: str) -> str:
    """Enqueue a triage job via arq; returns the job ID."""
    pool: ArqRedis = await create_pool(_redis_settings())
    job = await pool.enqueue_job("triage_ticket", ticket_id)
    await pool.aclose()
    return job.job_id if job else ticket_id


async def publish_event(ticket_id: str, event_json: str) -> None:
    """Publish an agent event to the Redis channel for SSE streaming."""
    pool: ArqRedis = await create_pool(_redis_settings())
    await pool.publish(f"ticket:{ticket_id}:events", event_json)  # type: ignore[misc]
    await pool.aclose()
