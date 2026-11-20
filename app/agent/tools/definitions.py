"""Tool implementations called by the triage agent during its agentic loop."""
import json
import uuid
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.ticket import HumanQueueEntry, Ticket, TicketStatus

# OpenAI tool schemas — keep in sync with the Python functions below
TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "lookup_order",
            "description": "Look up an order by ID and return its current status, items, shipping details.",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string", "description": "The order ID mentioned by the customer"}
                },
                "required": ["order_id"],
                "additionalProperties": False,
            },
            "strict": True,
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_kb",
            "description": "Semantic search over the support knowledge base. Returns the top 3 most relevant articles.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Natural language search query"}
                },
                "required": ["query"],
                "additionalProperties": False,
            },
            "strict": True,
        },
    },
    {
        "type": "function",
        "function": {
            "name": "draft_reply",
            "description": "Generate a polished, empathetic reply to send to the customer. Call this after gathering context.",
            "parameters": {
                "type": "object",
                "properties": {
                    "tone": {
                        "type": "string",
                        "enum": ["empathetic", "professional", "apologetic", "informational"],
                        "description": "Tone of the reply",
                    },
                    "key_points": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Main points to address in the reply",
                    },
                },
                "required": ["tone", "key_points"],
                "additionalProperties": False,
            },
            "strict": True,
        },
    },
    {
        "type": "function",
        "function": {
            "name": "escalate_human",
            "description": "Escalate this ticket to a human agent. Call when confidence is low or issue is complex.",
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string", "description": "Clear reason for escalation"},
                    "urgency": {
                        "type": "string",
                        "enum": ["low", "medium", "high"],
                        "description": "How urgently a human needs to respond",
                    },
                },
                "required": ["reason", "urgency"],
                "additionalProperties": False,
            },
            "strict": True,
        },
    },
]


async def lookup_order(order_id: str, **_: Any) -> str:
    """Mock order lookup — returns plausible order data."""
    mock_orders = {
        "123": {"status": "shipped", "carrier": "DHL", "tracking": "DHL9876543", "eta": "2026-11-22"},
        "456": {"status": "processing", "items": ["Blue T-shirt x1"], "placed": "2026-11-18"},
        "789": {"status": "delivered", "delivered_at": "2026-11-15", "items": ["Laptop Stand x1"]},
    }
    order_num = order_id.lstrip("#").strip()
    data = mock_orders.get(order_num, {"status": "not_found", "order_id": order_id})
    return json.dumps({"order_id": order_id, **data})


async def search_kb(query: str, db: AsyncSession, embed_fn: Any, **_: Any) -> str:
    """Semantic search using pgvector. Falls back to keyword match if embeddings unavailable."""
    try:
        query_embedding = await embed_fn(query)
        # pgvector cosine distance — lower is more similar
        result = await db.execute(
            text(
                """
                SELECT title, content, 1 - (embedding <=> :embedding::vector) AS similarity
                FROM kb_articles
                ORDER BY embedding <=> :embedding::vector
                LIMIT 3
                """
            ),
            {"embedding": str(query_embedding)},
        )
        rows = result.fetchall()
        if rows:
            articles = [{"title": r[0], "content": r[1], "similarity": round(r[2], 3)} for r in rows]
            return json.dumps({"results": articles})
    except Exception:
        pass  # Fall through to static fallback

    # Static fallback when DB not available (tests / no pgvector)
    fallback = [
        {"title": "Return Policy", "content": "Items can be returned within 30 days with receipt for a full refund.", "similarity": 0.8},
        {"title": "Shipping Times", "content": "Standard delivery takes 3-5 business days. Express is 1-2 days.", "similarity": 0.75},
        {"title": "Billing FAQ", "content": "Charges appear within 24 hours. Contact us if you see an unexpected charge.", "similarity": 0.7},
    ]
    return json.dumps({"results": fallback, "source": "fallback"})


async def draft_reply(tone: str, key_points: list[str], subject: str, body: str, **_: Any) -> str:
    """Returns a structured reply draft — the LLM will refine this."""
    points_text = "\n".join(f"- {p}" for p in key_points)
    return json.dumps({
        "draft": f"Thank you for reaching out. We understand your concern about: {subject}.\n\n{points_text}\n\nPlease let us know if there is anything else we can help with.",
        "tone": tone,
        "note": "Refine this draft using the context you have gathered before including it in the classification.",
    })


async def escalate_human(
    reason: str,
    urgency: str,
    ticket_id: str,
    db: AsyncSession,
    **_: Any,
) -> str:
    """Writes the ticket to the human queue in the DB."""
    result = await db.execute(select(Ticket).where(Ticket.id == uuid.UUID(ticket_id)))
    ticket = result.scalar_one_or_none()
    if ticket:
        ticket.status = TicketStatus.human_review.value
        entry = HumanQueueEntry(ticket_id=ticket.id, reason=reason)
        db.add(entry)
        await db.commit()
    return json.dumps({"escalated": True, "reason": reason, "urgency": urgency, "ticket_id": ticket_id})
