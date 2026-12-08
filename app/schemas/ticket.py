import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.db.models.ticket import TicketCategory, TicketPriority, TicketStatus


class TicketCreate(BaseModel):
    subject: str = Field(..., min_length=3, max_length=500)
    body: str = Field(..., min_length=10)


class TicketPatch(BaseModel):
    status: TicketStatus | None = None
    assigned_to: str | None = None
    draft_reply: str | None = None


class TicketResponse(BaseModel):
    id: uuid.UUID
    subject: str
    body: str
    status: str
    category: TicketCategory | None = None
    priority: TicketPriority | None = None
    sentiment: str | None = None
    confidence: float | None = None
    draft_reply: str | None = None
    agent_metadata: dict | None = None
    customer_email: str | None = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class TicketCreateResponse(BaseModel):
    ticket_id: uuid.UUID
    job_id: str
    status: str


class HumanQueueItemResponse(BaseModel):
    id: uuid.UUID
    ticket_id: uuid.UUID
    reason: str
    assigned_to: str | None = None
    created_at: datetime

    model_config = {"from_attributes": True}
