import asyncio
import uuid
from collections.abc import AsyncGenerator

import redis.asyncio as aioredis
from fastapi import APIRouter, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from app.api.deps import CurrentUser, DB
from app.core.config import settings
from app.db.models.ticket import HumanQueueEntry, Ticket, TicketStatus
from app.db.models.user import User
from app.schemas.ticket import (
    HumanQueueItemResponse,
    TicketCreate,
    TicketCreateResponse,
    TicketPatch,
    TicketResponse,
)
from app.worker.tasks import enqueue_triage

router = APIRouter(prefix="/tickets", tags=["tickets"])

SSE_TIMEOUT_SECONDS = 120


@router.post("", response_model=TicketCreateResponse, status_code=status.HTTP_201_CREATED)
async def create_ticket(payload: TicketCreate, user: CurrentUser, db: DB) -> TicketCreateResponse:
    ticket = Ticket(user_id=user.id, subject=payload.subject, body=payload.body)
    db.add(ticket)
    await db.commit()
    await db.refresh(ticket)

    job_id = await enqueue_triage(str(ticket.id))
    return TicketCreateResponse(ticket_id=ticket.id, job_id=job_id, status=ticket.status)


@router.get("/{ticket_id}", response_model=TicketResponse)
async def get_ticket(ticket_id: uuid.UUID, user: CurrentUser, db: DB) -> TicketResponse:
    result = await db.execute(select(Ticket).where(Ticket.id == ticket_id, Ticket.user_id == user.id))
    ticket = result.scalar_one_or_none()
    if ticket is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found")
    return TicketResponse.model_validate(ticket)


@router.patch("/{ticket_id}", response_model=TicketResponse)
async def patch_ticket(ticket_id: uuid.UUID, payload: TicketPatch, user: CurrentUser, db: DB) -> TicketResponse:
    result = await db.execute(select(Ticket).where(Ticket.id == ticket_id, Ticket.user_id == user.id))
    ticket = result.scalar_one_or_none()
    if ticket is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found")

    if payload.status is not None:
        ticket.status = payload.status.value
    if payload.draft_reply is not None:
        ticket.draft_reply = payload.draft_reply
    await db.commit()
    await db.refresh(ticket)
    return TicketResponse.model_validate(ticket)


@router.get("/{ticket_id}/stream")
async def stream_ticket_events(ticket_id: uuid.UUID, user: CurrentUser, db: DB) -> StreamingResponse:
    result = await db.execute(select(Ticket).where(Ticket.id == ticket_id, Ticket.user_id == user.id))
    if result.scalar_one_or_none() is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found")

    channel = f"ticket:{ticket_id}:events"

    async def event_generator() -> AsyncGenerator[str, None]:
        redis = aioredis.from_url(settings.redis_url)
        pubsub = redis.pubsub()
        await pubsub.subscribe(channel)

        try:
            deadline = asyncio.get_event_loop().time() + SSE_TIMEOUT_SECONDS
            async for message in pubsub.listen():
                if asyncio.get_event_loop().time() > deadline:
                    break
                if message["type"] != "message":
                    continue
                data: bytes = message["data"]
                yield f"data: {data.decode()}\n\n"
                # Stop streaming once the agent signals completion or error
                try:
                    import json
                    parsed = json.loads(data)
                    if parsed.get("step") in ("done", "error"):
                        break
                except Exception:
                    pass
        finally:
            await pubsub.unsubscribe(channel)
            await pubsub.aclose()
            await redis.aclose()

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@router.get("", response_model=list[TicketResponse])
async def list_tickets(user: CurrentUser, db: DB) -> list[TicketResponse]:
    result = await db.execute(
        select(Ticket).where(Ticket.user_id == user.id).order_by(Ticket.created_at.desc()).limit(50)
    )
    return [TicketResponse.model_validate(t) for t in result.scalars().all()]


queue_router = APIRouter(prefix="/queue", tags=["queue"])


@queue_router.get("/human", response_model=list[HumanQueueItemResponse])
async def list_human_queue(user: CurrentUser, db: DB) -> list[HumanQueueItemResponse]:
    result = await db.execute(
        select(HumanQueueEntry).order_by(HumanQueueEntry.created_at.asc()).limit(100)
    )
    return [HumanQueueItemResponse.model_validate(e) for e in result.scalars().all()]


@queue_router.get("/tickets", response_model=list[TicketResponse])
async def list_queue_tickets(user: CurrentUser, db: DB) -> list[TicketResponse]:
    """Return all human_review / resolved / closed tickets — not filtered by owner."""
    result = await db.execute(
        select(Ticket, User.email)
        .join(User, Ticket.user_id == User.id)
        .where(Ticket.status.in_([
            TicketStatus.human_review.value,
            TicketStatus.resolved.value,
            TicketStatus.closed.value,
        ]))
        .order_by(Ticket.created_at.desc())
        .limit(100)
    )
    rows = result.all()
    return [
        TicketResponse.model_validate(ticket).model_copy(update={"customer_email": email})
        for ticket, email in rows
    ]


@queue_router.patch("/tickets/{ticket_id}", response_model=TicketResponse)
async def patch_queue_ticket(ticket_id: uuid.UUID, payload: TicketPatch, user: CurrentUser, db: DB) -> TicketResponse:
    """Update any ticket status/reply regardless of owner — for human reviewers."""
    result = await db.execute(select(Ticket).where(Ticket.id == ticket_id))
    ticket = result.scalar_one_or_none()
    if ticket is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found")
    if payload.status is not None:
        ticket.status = payload.status.value
    if payload.draft_reply is not None:
        ticket.draft_reply = payload.draft_reply
    await db.commit()
    await db.refresh(ticket)
    return TicketResponse.model_validate(ticket)
