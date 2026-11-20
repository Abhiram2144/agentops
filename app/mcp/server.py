"""FastMCP server — exposes agent tools to external MCP clients (e.g. Claude Desktop)."""
from __future__ import annotations

import structlog
from mcp.server.mcpserver import MCPServer

from app.agent.tools.definitions import draft_reply, escalate_human, lookup_order, search_kb
from app.core.config import settings
from app.db.session import AsyncSessionLocal

logger = structlog.get_logger(__name__)

mcp = MCPServer(
    name="AgentOps",
    instructions=(
        "Tools for the AgentOps support-ticket triage system. "
        "Use these to look up orders, search the knowledge base, draft replies, and escalate tickets."
    ),
)


def _make_embed_fn():  # type: ignore[return]
    """Returns an embedding function backed by OpenAI. Returns a no-op if no API key is set."""
    if not settings.openai_api_key:
        async def _no_key(text: str) -> list[float]:
            raise ValueError("OPENAI_API_KEY not configured — KB search using fallback")
        return _no_key

    from openai import AsyncOpenAI
    client = AsyncOpenAI(api_key=settings.openai_api_key)

    async def embed(text: str) -> list[float]:
        resp = await client.embeddings.create(model=settings.llm_embedding_model, input=text)
        return resp.data[0].embedding

    return embed


@mcp.tool()
async def mcp_lookup_order(order_id: str) -> str:
    """Look up an order by its ID and return status, tracking info, and line items."""
    logger.info("mcp_tool_called", tool="lookup_order", order_id=order_id)
    return await lookup_order(order_id=order_id)


@mcp.tool()
async def mcp_search_kb(query: str) -> str:
    """Semantic search over the support knowledge base. Returns the top 3 relevant articles."""
    logger.info("mcp_tool_called", tool="search_kb", query=query)
    async with AsyncSessionLocal() as db:
        return await search_kb(query=query, db=db, embed_fn=_make_embed_fn())


@mcp.tool()
async def mcp_draft_reply(tone: str, key_points: list[str]) -> str:
    """Generate a customer-facing reply draft.

    Args:
        tone: One of 'empathetic', 'professional', 'apologetic', 'informational'
        key_points: List of main points to address
    """
    logger.info("mcp_tool_called", tool="draft_reply", tone=tone)
    return await draft_reply(tone=tone, key_points=key_points, subject="", body="")


@mcp.tool()
async def mcp_escalate_human(ticket_id: str, reason: str, urgency: str) -> str:
    """Escalate a ticket to the human review queue.

    Args:
        ticket_id: UUID of the ticket to escalate
        reason: Clear explanation of why human review is needed
        urgency: One of 'low', 'medium', 'high'
    """
    logger.info("mcp_tool_called", tool="escalate_human", ticket_id=ticket_id, reason=reason)
    async with AsyncSessionLocal() as db:
        return await escalate_human(
            reason=reason, urgency=urgency, ticket_id=ticket_id, db=db
        )
