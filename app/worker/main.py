"""arq worker — processes triage jobs from the Redis queue."""
import logging
from typing import Any

from arq.connections import RedisSettings
from sqlalchemy import select

from app.agent.schemas import AgentEvent
from app.agent.triage_agent import TriageAgent
from app.core.config import settings
from app.core.telemetry import configure_telemetry
from app.db.models.ticket import Ticket, TicketStatus
from app.db.session import AsyncSessionLocal

logger = logging.getLogger(__name__)


async def triage_ticket(ctx: dict[str, Any], ticket_id: str) -> dict[str, Any]:
    """arq job function — runs the full triage pipeline for one ticket."""
    logger.info("triage_ticket started: %s", ticket_id)

    async with AsyncSessionLocal() as db:
        result = await db.execute(select(Ticket).where(Ticket.id == ticket_id))  # type: ignore[arg-type]
        ticket = result.scalar_one_or_none()
        if ticket is None:
            logger.error("Ticket not found: %s", ticket_id)
            return {"error": "not_found"}

        ticket.status = TicketStatus.processing.value
        await db.commit()

        redis = ctx["redis"]

        async def stream_event(event: AgentEvent) -> None:
            await redis.publish(f"ticket:{ticket_id}:events", event.model_dump_json())

        agent: TriageAgent = ctx.get("agent") or TriageAgent()

        try:
            triage_result = await agent.triage(
                ticket_id=ticket_id,
                subject=ticket.subject,
                body=ticket.body,
                db=db,
                event_callback=stream_event,
            )
        except Exception as exc:
            logger.exception("Triage failed for ticket %s: %s", ticket_id, exc)
            await db.rollback()
            ticket.status = TicketStatus.human_review.value
            await db.commit()
            return {"error": str(exc)}

        clf = triage_result.classification
        ticket.status = TicketStatus.human_review.value if clf.escalate_to_human else TicketStatus.classified.value
        ticket.category = clf.category.value
        ticket.priority = clf.priority.value
        ticket.sentiment = clf.sentiment
        ticket.confidence = clf.confidence
        ticket.draft_reply = clf.suggested_reply or None
        ticket.agent_metadata = {
            "model": triage_result.model_used,
            "prompt_version": triage_result.prompt_version,
            "input_tokens": triage_result.input_tokens,
            "output_tokens": triage_result.output_tokens,
            "cost_usd": triage_result.cost_usd,
            "summary": clf.summary,
            "urgency": clf.urgency,
            "escalation_reason": clf.escalation_reason,
            "tool_results": triage_result.tool_results,
        }
        await db.commit()

        # Publish "done" AFTER commit so the browser fetches already-persisted data
        import json as _json
        await ctx["redis"].publish(
            f"ticket:{ticket_id}:events",
            _json.dumps({"ticket_id": ticket_id, "step": "done", "data": {}}),
        )
        logger.info(
            "triage_ticket complete: %s category=%s priority=%s confidence=%.2f cost=$%.4f",
            ticket_id, clf.category, clf.priority, clf.confidence, triage_result.cost_usd,
        )

    return {"ticket_id": ticket_id, "status": ticket.status, "cost_usd": triage_result.cost_usd}


async def startup(ctx: dict[str, Any]) -> None:
    # Initialize telemetry (including Langfuse) before the agent is instantiated
    # so that env vars are set before langfuse.openai patches the OpenAI client.
    configure_telemetry(settings.tracing_exporter)
    ctx["agent"] = TriageAgent()


async def shutdown(ctx: dict[str, Any]) -> None:
    if settings.tracing_exporter == "langfuse":
        try:
            from langfuse import get_client
            get_client().flush()
        except Exception:
            pass


class WorkerSettings:
    on_startup = startup
    on_shutdown = shutdown
    functions = [triage_ticket]
    redis_settings = RedisSettings.from_dsn(settings.redis_url)
    max_jobs = 10
    job_timeout = 120


if __name__ == "__main__":
    import asyncio
    import logging

    from arq import run_worker

    logging.basicConfig(level=logging.INFO)
    asyncio.run(run_worker(WorkerSettings))  # type: ignore[arg-type]
