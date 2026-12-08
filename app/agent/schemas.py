from typing import Any, Literal

from pydantic import BaseModel, Field

from app.db.models.ticket import TicketCategory, TicketPriority


class TicketClassification(BaseModel):
    category: TicketCategory
    priority: TicketPriority
    sentiment: Literal["positive", "neutral", "negative", "angry"]
    urgency: Literal["low", "medium", "high"]
    confidence: float = Field(ge=0.0, le=1.0, description="Agent confidence 0-1")
    summary: str = Field(description="One-sentence summary of the issue")
    suggested_reply: str = Field(default="", description="Customer-facing reply to send. Copy the full draft text from the draft_reply tool result into this field.")
    escalate_to_human: bool = False
    escalation_reason: str | None = None


class AgentEvent(BaseModel):
    """Streamed over SSE as the agent works."""
    ticket_id: str
    step: Literal["started", "tool_call", "tool_result", "classifying", "complete", "done", "error"]
    data: dict[str, Any] = Field(default_factory=dict)


class TriageResult(BaseModel):
    classification: TicketClassification
    events: list[AgentEvent]
    prompt_version: str
    model_used: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    tool_results: dict[str, Any] = Field(default_factory=dict)
