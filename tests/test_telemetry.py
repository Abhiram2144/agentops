"""Tests that OTel spans are emitted correctly during triage."""
import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
import app.agent.triage_agent as agent_module
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.agent.schemas import TicketClassification
from app.db.models import Base

TEST_DB_URL = "sqlite+aiosqlite:///:memory:"


@pytest.fixture(autouse=True)
def patched_tracer():
    """Patch the module-level tracer to use an in-memory exporter."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))

    original_tracer = agent_module.tracer
    agent_module.tracer = provider.get_tracer("agentops.triage.test")

    yield exporter

    agent_module.tracer = original_tracer
    exporter.clear()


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


def _make_function_mock(name: str, arguments: str) -> MagicMock:
    """Create a mock for tc.function where .name is a real string attribute."""
    fn = MagicMock()
    # Must assign AFTER creation — MagicMock(name=...) sets the mock display name, not an attribute
    fn.name = name
    fn.arguments = arguments
    return fn


def _make_mock_client(classification: dict[str, Any]):
    client = MagicMock()

    stop_msg = MagicMock()
    stop_msg.tool_calls = None
    stop_choice = MagicMock()
    stop_choice.finish_reason = "stop"
    stop_choice.message = stop_msg
    stop_resp = MagicMock()
    stop_resp.choices = [stop_choice]
    stop_resp.usage = MagicMock(prompt_tokens=50, completion_tokens=20)
    client.chat.completions.create = AsyncMock(return_value=stop_resp)

    parsed_clf = TicketClassification(**classification)
    parse_msg = MagicMock()
    parse_msg.parsed = parsed_clf
    parse_choice = MagicMock()
    parse_choice.message = parse_msg
    parse_resp = MagicMock()
    parse_resp.choices = [parse_choice]
    parse_resp.usage = MagicMock(prompt_tokens=40, completion_tokens=20)
    client.beta.chat.completions.parse = AsyncMock(return_value=parse_resp)
    return client


@pytest.mark.asyncio
async def test_triage_emits_root_span(patched_tracer: InMemorySpanExporter, db: Any) -> None:
    client = _make_mock_client({
        "category": "billing", "priority": "medium", "sentiment": "neutral",
        "urgency": "medium", "confidence": 0.85, "summary": "Billing question.",
        "escalate_to_human": False,
    })
    agent = agent_module.TriageAgent(client=client)
    await agent.triage(
        ticket_id="00000000-0000-0000-0000-000000000010",
        subject="Invoice query",
        body="I have a question about my latest invoice.",
        db=db,
    )

    span_names = [s.name for s in patched_tracer.get_finished_spans()]
    assert "triage.ticket" in span_names
    assert "triage.classify" in span_names


@pytest.mark.asyncio
async def test_root_span_has_ticket_attributes(patched_tracer: InMemorySpanExporter, db: Any) -> None:
    client = _make_mock_client({
        "category": "technical", "priority": "high", "sentiment": "negative",
        "urgency": "high", "confidence": 0.9, "summary": "Login broken.",
        "escalate_to_human": False,
    })
    ticket_id = "00000000-0000-0000-0000-000000000011"
    await agent_module.TriageAgent(client=client).triage(
        ticket_id=ticket_id,
        subject="Can't log in",
        body="I cannot log in since yesterday.",
        db=db,
    )

    root = next(s for s in patched_tracer.get_finished_spans() if s.name == "triage.ticket")
    assert root.attributes["ticket.id"] == ticket_id
    assert root.attributes["triage.category"] == "technical"
    assert root.attributes["triage.confidence"] == 0.9
    assert root.attributes["llm.cost_usd"] >= 0


@pytest.mark.asyncio
async def test_tool_call_emits_span(patched_tracer: InMemorySpanExporter, db: Any) -> None:
    client = MagicMock()

    tc = MagicMock()
    tc.id = "call_0"
    tc.function = _make_function_mock("lookup_order", json.dumps({"order_id": "123"}))

    tc_msg = MagicMock()
    tc_msg.tool_calls = [tc]
    tc_choice = MagicMock()
    tc_choice.finish_reason = "tool_calls"
    tc_choice.message = tc_msg
    tc_resp = MagicMock()
    tc_resp.choices = [tc_choice]
    tc_resp.usage = MagicMock(prompt_tokens=80, completion_tokens=30)

    stop_msg = MagicMock()
    stop_msg.tool_calls = None
    stop_choice = MagicMock()
    stop_choice.finish_reason = "stop"
    stop_choice.message = stop_msg
    stop_resp = MagicMock()
    stop_resp.choices = [stop_choice]
    stop_resp.usage = MagicMock(prompt_tokens=50, completion_tokens=20)

    client.chat.completions.create = AsyncMock(side_effect=[tc_resp, stop_resp])

    parsed_clf = TicketClassification(
        category="shipping", priority="high", sentiment="negative",  # type: ignore[arg-type]
        urgency="high", confidence=0.88, summary="Package lost.",
        escalate_to_human=False,
    )
    parse_msg = MagicMock()
    parse_msg.parsed = parsed_clf
    parse_choice = MagicMock()
    parse_choice.message = parse_msg
    parse_resp = MagicMock()
    parse_resp.choices = [parse_choice]
    parse_resp.usage = MagicMock(prompt_tokens=60, completion_tokens=25)
    client.beta.chat.completions.parse = AsyncMock(return_value=parse_resp)

    await agent_module.TriageAgent(client=client).triage(
        ticket_id="00000000-0000-0000-0000-000000000012",
        subject="Package lost",
        body="Order #123 never arrived.",
        db=db,
    )

    span_names = [s.name for s in patched_tracer.get_finished_spans()]
    assert "triage.tool.lookup_order" in span_names
