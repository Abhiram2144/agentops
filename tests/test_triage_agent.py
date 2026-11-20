"""Unit tests for TriageAgent — all LLM calls are mocked."""
import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.agent.schemas import AgentEvent, TicketClassification, TriageResult
from app.agent.triage_agent import TriageAgent
from app.db.models import Base

TEST_DB_URL = "sqlite+aiosqlite:///:memory:"


@pytest.fixture
async def db():
    engine = create_async_engine(TEST_DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        yield session
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


def _mock_openai_client(tool_calls: list[dict[str, Any]], classification: dict[str, Any]):
    """Build a mock AsyncOpenAI client that returns specified tool calls then a classification."""
    client = MagicMock()

    # --- tool-calling response ---
    def _make_tc(i: int, tc: dict) -> MagicMock:
        m = MagicMock()
        m.id = f"call_{i}"
        fn = MagicMock()
        fn.name = tc["name"]  # must assign after creation; MagicMock(name=x) sets display name, not attribute
        fn.arguments = json.dumps(tc["args"])
        m.function = fn
        return m

    tc_message = MagicMock()
    tc_message.tool_calls = [_make_tc(i, tc) for i, tc in enumerate(tool_calls)]
    tc_choice = MagicMock()
    tc_choice.finish_reason = "tool_calls"
    tc_choice.message = tc_message

    tool_response = MagicMock()
    tool_response.choices = [tc_choice]
    tool_response.usage = MagicMock(prompt_tokens=100, completion_tokens=50)

    # --- final stop response ---
    stop_message = MagicMock()
    stop_message.tool_calls = None
    stop_choice = MagicMock()
    stop_choice.finish_reason = "stop"
    stop_choice.message = stop_message

    stop_response = MagicMock()
    stop_response.choices = [stop_choice]
    stop_response.usage = MagicMock(prompt_tokens=50, completion_tokens=20)

    # completions.create: first call returns tool_calls, second returns stop
    client.chat.completions.create = AsyncMock(side_effect=[tool_response, stop_response])

    # beta.chat.completions.parse: returns structured classification
    parsed_clf = TicketClassification(**classification)
    parse_message = MagicMock()
    parse_message.parsed = parsed_clf
    parse_choice = MagicMock()
    parse_choice.message = parse_message
    parse_response = MagicMock()
    parse_response.choices = [parse_choice]
    parse_response.usage = MagicMock(prompt_tokens=80, completion_tokens=40)
    client.beta.chat.completions.parse = AsyncMock(return_value=parse_response)

    return client


@pytest.mark.asyncio
async def test_triage_billing_ticket(db: AsyncSession) -> None:
    mock_client = _mock_openai_client(
        tool_calls=[{"name": "search_kb", "args": {"query": "charged twice billing"}}],
        classification={
            "category": "billing",
            "priority": "high",
            "sentiment": "angry",
            "urgency": "high",
            "confidence": 0.92,
            "summary": "Customer charged twice for the same order.",
            "suggested_reply": "We apologise for the double charge. We will refund within 3-5 business days.",
            "escalate_to_human": False,
        },
    )

    agent = TriageAgent(client=mock_client)
    events: list[AgentEvent] = []

    async def capture(event: AgentEvent) -> None:
        events.append(event)

    result = await agent.triage(
        ticket_id="00000000-0000-0000-0000-000000000001",
        subject="Charged twice!",
        body="I was charged twice for order #456. Please refund immediately.",
        db=db,
        event_callback=capture,
    )

    assert isinstance(result, TriageResult)
    assert result.classification.category.value == "billing"
    assert result.classification.priority.value == "high"
    assert result.classification.confidence == 0.92
    assert not result.classification.escalate_to_human
    assert result.cost_usd > 0

    steps = [e.step for e in events]
    assert "started" in steps
    assert "tool_call" in steps
    assert "tool_result" in steps
    assert "classifying" in steps
    assert "complete" in steps


@pytest.mark.asyncio
async def test_triage_low_confidence_escalates(db: AsyncSession) -> None:
    mock_client = _mock_openai_client(
        tool_calls=[],
        classification={
            "category": "general",
            "priority": "medium",
            "sentiment": "neutral",
            "urgency": "medium",
            "confidence": 0.45,
            "summary": "Unclear issue — needs human review.",
            "escalate_to_human": True,
            "escalation_reason": "Confidence below threshold",
        },
    )
    # No tool calls — first create call returns stop immediately
    stop_msg = MagicMock()
    stop_msg.tool_calls = None
    stop_choice = MagicMock()
    stop_choice.finish_reason = "stop"
    stop_choice.message = stop_msg
    stop_resp = MagicMock()
    stop_resp.choices = [stop_choice]
    stop_resp.usage = MagicMock(prompt_tokens=40, completion_tokens=10)
    mock_client.chat.completions.create = AsyncMock(return_value=stop_resp)

    agent = TriageAgent(client=mock_client)
    result = await agent.triage(
        ticket_id="00000000-0000-0000-0000-000000000002",
        subject="Something weird",
        body="I don't know what happened but something is off.",
        db=db,
    )

    assert result.classification.escalate_to_human is True
    assert result.classification.confidence == 0.45


@pytest.mark.asyncio
async def test_triage_shipping_ticket(db: AsyncSession) -> None:
    mock_client = _mock_openai_client(
        tool_calls=[
            {"name": "lookup_order", "args": {"order_id": "123"}},
            {"name": "search_kb", "args": {"query": "package not arrived shipping delay"}},
        ],
        classification={
            "category": "shipping",
            "priority": "high",
            "sentiment": "negative",
            "urgency": "high",
            "confidence": 0.88,
            "summary": "Order #123 hasn't arrived after 2 weeks.",
            "suggested_reply": "We're sorry your order has been delayed. Your tracking number is DHL9876543.",
            "escalate_to_human": False,
        },
    )

    agent = TriageAgent(client=mock_client)
    result = await agent.triage(
        ticket_id="00000000-0000-0000-0000-000000000003",
        subject="Order #123 not arrived",
        body="My order #123 placed 2 weeks ago has not arrived. Please help.",
        db=db,
    )

    assert result.classification.category.value == "shipping"
    assert result.classification.suggested_reply is not None
    # lookup_order and search_kb should both have been called
    assert mock_client.chat.completions.create.call_count >= 1
