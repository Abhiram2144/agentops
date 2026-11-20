"""Tests for the MCP server: auth middleware and tool function correctness."""
import json

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.security import create_access_token
from app.mcp.auth import MCPBearerAuthMiddleware


# --- minimal ASGI echo app for auth middleware tests ---

async def _echo_app(scope, receive, send):
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"ok"})


protected = MCPBearerAuthMiddleware(_echo_app)


@pytest.mark.asyncio
async def test_mcp_auth_rejects_missing_token() -> None:
    async with AsyncClient(transport=ASGITransport(app=protected), base_url="http://test") as ac:
        resp = await ac.post("/mcp")
    assert resp.status_code == 401
    assert "Missing" in resp.json()["error"]


@pytest.mark.asyncio
async def test_mcp_auth_rejects_invalid_token() -> None:
    async with AsyncClient(transport=ASGITransport(app=protected), base_url="http://test") as ac:
        resp = await ac.post("/mcp", headers={"Authorization": "Bearer bad.token.here"})
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_mcp_auth_allows_valid_token() -> None:
    token = create_access_token("test-user-id")
    async with AsyncClient(transport=ASGITransport(app=protected), base_url="http://test") as ac:
        resp = await ac.post("/mcp", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200


# --- MCP tool function correctness ---

@pytest.mark.asyncio
async def test_mcp_lookup_order_known() -> None:
    from app.mcp.server import mcp_lookup_order
    result = await mcp_lookup_order(order_id="123")
    data = json.loads(result)
    assert data["status"] == "shipped"
    assert "tracking" in data


@pytest.mark.asyncio
async def test_mcp_lookup_order_unknown() -> None:
    from app.mcp.server import mcp_lookup_order
    result = await mcp_lookup_order(order_id="UNKNOWN-999")
    data = json.loads(result)
    assert data["status"] == "not_found"


@pytest.mark.asyncio
async def test_mcp_draft_reply() -> None:
    from app.mcp.server import mcp_draft_reply
    result = await mcp_draft_reply(
        tone="empathetic",
        key_points=["Acknowledge the delay", "Provide tracking number"],
    )
    data = json.loads(result)
    assert "draft" in data
    assert data["tone"] == "empathetic"


@pytest.mark.asyncio
async def test_mcp_search_kb_fallback() -> None:
    """search_kb should return fallback results when pgvector DB is unavailable."""
    from app.mcp.server import mcp_search_kb
    # DB not running in test — should hit the static fallback
    result = await mcp_search_kb(query="return policy")
    data = json.loads(result)
    assert "results" in data
    assert len(data["results"]) > 0
    assert "title" in data["results"][0]


@pytest.mark.asyncio
async def test_mcp_tools_registered() -> None:
    """All 4 tools should be registered on the MCP server."""
    from app.mcp.server import mcp
    tools = await mcp.list_tools()
    tool_names = {t.name for t in tools}
    assert "mcp_lookup_order" in tool_names
    assert "mcp_search_kb" in tool_names
    assert "mcp_draft_reply" in tool_names
    assert "mcp_escalate_human" in tool_names
