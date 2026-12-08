"""Tool implementations called by the triage agent during its agentic loop."""
import json
import uuid
from typing import Any

import structlog
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.order import Order
from app.db.models.ticket import HumanQueueEntry, Ticket, TicketStatus

logger = structlog.get_logger(__name__)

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


async def lookup_order(order_id: str, db: AsyncSession, **_: Any) -> str:
    """Look up an order from the database by order number."""
    order_number = order_id.lstrip("#").strip()
    try:
        result = await db.execute(select(Order).where(Order.order_number == order_number))
        order = result.scalar_one_or_none()
        if order is None:
            return json.dumps({"order_id": order_id, "status": "not_found"})
        return json.dumps({
            "order_id": order_id,
            "order_number": order.order_number,
            "status": order.status,
            "customer_email": order.customer_email,
            "carrier": order.carrier,
            "tracking": order.tracking_number,
            "items": order.items,
            "total_amount": order.total_amount,
            "placed_at": order.placed_at.isoformat() if order.placed_at else None,
            "eta": order.eta,
            "delivered_at": order.delivered_at.isoformat() if order.delivered_at else None,
            "notes": order.notes,
        })
    except Exception as exc:
        # Rollback so the session is usable for subsequent tool calls
        await db.rollback()
        logger.warning("lookup_order_db_failed", error=str(exc), order_id=order_id)
        return json.dumps({"order_id": order_id, "status": "not_found", "error": "Database unavailable"})


async def search_kb(query: str, db: AsyncSession, embed_fn: Any, **_: Any) -> str:
    """Search KB articles. Tries pgvector semantic search, then keyword search, then static fallback."""
    # 1. Semantic search via pgvector
    try:
        query_embedding = await embed_fn(query)
        result = await db.execute(
            text(
                """
                SELECT title, content, 1 - (embedding <=> CAST(:embedding AS vector)) AS similarity
                FROM kb_articles
                WHERE embedding IS NOT NULL
                ORDER BY embedding <=> CAST(:embedding AS vector)
                LIMIT 3
                """
            ),
            {"embedding": str(query_embedding)},
        )
        rows = result.fetchall()
        if rows:
            articles = [{"title": r[0], "content": r[1], "similarity": round(r[2], 3)} for r in rows]
            return json.dumps({"results": articles, "source": "semantic"})
    except Exception:
        # Rollback the aborted transaction so subsequent queries on this session work
        await db.rollback()

    # 2. Keyword search over DB rows (works without embeddings)
    try:
        words = [w for w in query.lower().split() if len(w) > 3]
        if words:
            conditions = " OR ".join(
                f"(LOWER(title) LIKE :w{i} OR LOWER(content) LIKE :w{i})"
                for i in range(len(words))
            )
            params = {f"w{i}": f"%{w}%" for i, w in enumerate(words)}
            result = await db.execute(
                text(f"SELECT title, content FROM kb_articles WHERE {conditions} LIMIT 4"),
                params,
            )
            rows = result.fetchall()
            if rows:
                articles = [{"title": r[0], "content": r[1], "similarity": 0.6} for r in rows]
                return json.dumps({"results": articles, "source": "keyword"})
    except Exception as exc:
        await db.rollback()
        logger.warning("search_kb_keyword_failed", error=str(exc))

    # 3. Static fallback when DB is completely unavailable
    fallback = [
        {"title": "Return Policy", "content": "Items can be returned within 30 days with receipt for a full refund.", "similarity": 0.5},
        {"title": "Shipping Times", "content": "Standard delivery takes 3-5 business days. Express is 1-2 days.", "similarity": 0.5},
        {"title": "Billing FAQ", "content": "Charges appear within 24 hours. Contact us if you see an unexpected charge.", "similarity": 0.5},
    ]
    return json.dumps({"results": fallback, "source": "static_fallback"})


async def draft_reply(tone: str, key_points: list[str], subject: str, body: str, **_: Any) -> str:
    """Returns a structured reply draft — the LLM will refine this."""
    points_text = "\n".join(f"- {p}" for p in key_points)
    return json.dumps({
        "draft": f"Thank you for reaching out. We understand your concern about: {subject}.\n\n{points_text}\n\nPlease let us know if there is anything else we can help with.",
        "tone": tone,
        "note": "Use this draft as the suggested_reply in your final classification. Do not call draft_reply again.",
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
