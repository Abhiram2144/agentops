import pytest
from httpx import AsyncClient
from unittest.mock import AsyncMock, patch


async def _auth_header(client: AsyncClient) -> dict[str, str]:
    resp = await client.post(
        "/api/v1/auth/register", json={"email": "t@example.com", "password": "pass123"}
    )
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_create_ticket(client: AsyncClient) -> None:
    headers = await _auth_header(client)
    with patch("app.api.routes.tickets.enqueue_triage", new_callable=AsyncMock, return_value="job-1"):
        resp = await client.post(
            "/api/v1/tickets",
            json={"subject": "Order not arrived", "body": "My order #123 has not arrived after 2 weeks."},
            headers=headers,
        )
    assert resp.status_code == 201
    data = resp.json()
    assert data["status"] == "pending"
    assert "ticket_id" in data


@pytest.mark.asyncio
async def test_get_ticket(client: AsyncClient) -> None:
    headers = await _auth_header(client)
    with patch("app.api.routes.tickets.enqueue_triage", new_callable=AsyncMock, return_value="job-1"):
        create_resp = await client.post(
            "/api/v1/tickets",
            json={"subject": "Billing issue", "body": "I was charged twice for the same order."},
            headers=headers,
        )
    ticket_id = create_resp.json()["ticket_id"]
    resp = await client.get(f"/api/v1/tickets/{ticket_id}", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["id"] == ticket_id


@pytest.mark.asyncio
async def test_get_ticket_not_found(client: AsyncClient) -> None:
    headers = await _auth_header(client)
    resp = await client.get("/api/v1/tickets/00000000-0000-0000-0000-000000000000", headers=headers)
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_list_tickets(client: AsyncClient) -> None:
    headers = await _auth_header(client)
    with patch("app.api.routes.tickets.enqueue_triage", new_callable=AsyncMock, return_value="job-1"):
        for i in range(3):
            await client.post(
                "/api/v1/tickets",
                json={"subject": f"Issue {i}", "body": "Details about the issue here."},
                headers=headers,
            )
    resp = await client.get("/api/v1/tickets", headers=headers)
    assert resp.status_code == 200
    assert len(resp.json()) == 3
