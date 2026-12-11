"""TriageAgent — agentic loop over OpenAI tool calling with structured output."""
from __future__ import annotations

import json
import time
from typing import Any

import structlog

# Langfuse must be imported before the OpenAI client so the SDK can patch
# completions calls and attach them to the active trace.
from langfuse import get_client, observe, propagate_attributes
from openai import AsyncOpenAI
from openai.types.chat import ChatCompletionMessageParam
from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.prompts import DEFAULT_TRIAGE_PROMPT, PROMPT_VERSION
from app.agent.schemas import AgentEvent, TicketClassification, TriageResult
from app.agent.tools.definitions import (
    TOOL_SCHEMAS,
    escalate_human,
    lookup_order,
    search_kb,
)
from app.core.config import settings

logger = structlog.get_logger(__name__)
tracer = trace.get_tracer("agentops.triage")

# Cost per 1M tokens (USD)
_COST_PER_1M: dict[str, dict[str, float]] = {
    "gpt-4o-mini": {"input": 0.15, "output": 0.60},
    "gpt-4o": {"input": 2.50, "output": 10.00},
    "gpt-3.5-turbo": {"input": 0.50, "output": 1.50},
}

MAX_TURNS = 8


def _estimate_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    prices = _COST_PER_1M.get(model, {"input": 0.50, "output": 1.50})
    return (input_tokens * prices["input"] + output_tokens * prices["output"]) / 1_000_000


async def _get_embedding(text: str, client: AsyncOpenAI) -> list[float]:
    response = await client.embeddings.create(
        model=settings.llm_embedding_model,
        input=text,
    )
    return response.data[0].embedding


class TriageAgent:
    def __init__(self, client: AsyncOpenAI | None = None) -> None:
        if client is not None:
            self._client = client
        elif settings.tracing_exporter == "langfuse":
            # Use the langfuse-wrapped client so every completion becomes a
            # Langfuse generation nested under the active @observe() trace.
            from langfuse.openai import AsyncOpenAI as LangfuseAsyncOpenAI
            self._client = LangfuseAsyncOpenAI(api_key=settings.openai_api_key)
        else:
            self._client = AsyncOpenAI(api_key=settings.openai_api_key)

    @observe(name="triage-ticket")
    async def triage(
        self,
        ticket_id: str,
        subject: str,
        body: str,
        db: AsyncSession,
        event_callback: Any = None,
    ) -> TriageResult:
        # propagate_attributes sets session_id and tags on every child
        # observation (including auto-instrumented OpenAI generations).
        with propagate_attributes(session_id=ticket_id, tags=["triage", "support"]):
            with tracer.start_as_current_span("triage.ticket") as span:
                span.set_attribute("ticket.id", ticket_id)
                span.set_attribute("ticket.subject", subject[:200])
                result = await self._triage_inner(
                    ticket_id, subject, body, db, event_callback, span
                )

        # Explicitly set meaningful input/output on the root Langfuse observation
        # so it renders clearly without having to open child spans.
        get_client().update_current_span(
            input={"subject": subject, "body_preview": body[:300]},
            output={
                "category": result.classification.category.value,
                "priority": result.classification.priority.value,
                "confidence": result.classification.confidence,
                "escalated": result.classification.escalate_to_human,
                "summary": result.classification.summary,
            },
            metadata={
                "model": result.model_used,
                "cost_usd": round(result.cost_usd, 6),
                "input_tokens": result.input_tokens,
                "output_tokens": result.output_tokens,
            },
        )
        return result

    async def _triage_inner(
        self,
        ticket_id: str,
        subject: str,
        body: str,
        db: AsyncSession,
        event_callback: Any,
        root_span: trace.Span,
    ) -> TriageResult:
        events: list[AgentEvent] = []
        total_input_tokens = 0
        total_output_tokens = 0
        tool_results: dict[str, Any] = {}
        model = settings.llm_primary_model
        start_time = time.monotonic()

        log = logger.bind(ticket_id=ticket_id, model=model)

        async def emit(step: str, data: dict[str, Any]) -> None:
            event = AgentEvent(ticket_id=ticket_id, step=step, data=data)  # type: ignore[arg-type]
            events.append(event)
            if event_callback:
                await event_callback(event)

        await emit("started", {"subject": subject})
        log.info("triage_started", subject=subject)

        messages: list[ChatCompletionMessageParam] = [
            {"role": "system", "content": DEFAULT_TRIAGE_PROMPT},
            {"role": "user", "content": f"Subject: {subject}\n\nBody:\n{body}"},
        ]

        embed_fn = lambda q: _get_embedding(q, self._client)  # noqa: E731

        for turn in range(MAX_TURNS):
            with tracer.start_as_current_span(f"triage.llm_call.turn_{turn}") as llm_span:
                llm_span.set_attribute("llm.model", model)
                llm_span.set_attribute("triage.turn", turn)
                try:
                    response = await self._client.chat.completions.create(
                        model=model,
                        messages=messages,
                        tools=TOOL_SCHEMAS,  # type: ignore[arg-type]
                        tool_choice="auto",
                        temperature=0.2,
                    )
                except Exception as exc:
                    log.warning("primary_model_failed", error=str(exc), fallback=settings.llm_fallback_model)
                    llm_span.set_status(Status(StatusCode.ERROR, str(exc)))
                    model = settings.llm_fallback_model
                    response = await self._client.chat.completions.create(
                        model=model,
                        messages=messages,
                        tools=TOOL_SCHEMAS,  # type: ignore[arg-type]
                        tool_choice="auto",
                        temperature=0.2,
                    )

                usage = response.usage
                if usage:
                    total_input_tokens += usage.prompt_tokens
                    total_output_tokens += usage.completion_tokens
                    llm_span.set_attribute("llm.tokens.input", usage.prompt_tokens)
                    llm_span.set_attribute("llm.tokens.output", usage.completion_tokens)

            choice = response.choices[0]
            messages.append(choice.message)  # type: ignore[arg-type]

            if choice.finish_reason == "stop" or not choice.message.tool_calls:
                break

            for tc in choice.message.tool_calls:
                fn_name = tc.function.name
                fn_args: dict[str, Any] = json.loads(tc.function.arguments)

                await emit("tool_call", {"tool": fn_name, "args": fn_args})

                with tracer.start_as_current_span(f"triage.tool.{fn_name}") as tool_span:
                    tool_span.set_attribute("tool.name", fn_name)
                    tool_span.set_attribute("ticket.id", ticket_id)
                    tool_result = await self._run_tool(
                        fn_name, fn_args,
                        ticket_id=ticket_id, db=db, embed_fn=embed_fn,
                        subject=subject, body=body,
                    )

                log.info("tool_called", tool=fn_name, ticket_id=ticket_id)
                await emit("tool_result", {"tool": fn_name, "result": tool_result})
                try:
                    tool_results[fn_name] = json.loads(tool_result)
                except Exception:
                    pass

                messages.append({  # type: ignore[typeddict-item]
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": tool_result,
                })

        await emit("classifying", {})

        with tracer.start_as_current_span("triage.classify") as clf_span:
            clf_span.set_attribute("llm.model", model)
            try:
                clf_response = await self._client.beta.chat.completions.parse(
                    model=model,
                    messages=messages + [{
                        "role": "user",
                        "content": (
                            "Based on everything above, produce the final JSON classification. "
                            "For suggested_reply: write a complete, helpful reply to the customer using the actual data you retrieved "
                            "(order status, ETA, carrier, KB article details — be specific, not generic). "
                            "Set escalate_to_human=true ONLY if you explicitly called escalate_human during this conversation."
                        ),
                    }],
                    response_format=TicketClassification,
                    temperature=0.0,
                )
                clf_usage = clf_response.usage
                if clf_usage:
                    total_input_tokens += clf_usage.prompt_tokens
                    total_output_tokens += clf_usage.completion_tokens
                    clf_span.set_attribute("llm.tokens.input", clf_usage.prompt_tokens)
                    clf_span.set_attribute("llm.tokens.output", clf_usage.completion_tokens)

                classification = clf_response.choices[0].message.parsed
                if classification is None:
                    raise ValueError("Parsed classification was None")
            except Exception as exc:
                log.error("classification_failed", error=str(exc))
                clf_span.set_status(Status(StatusCode.ERROR, str(exc)))
                classification = TicketClassification(
                    category="general",  # type: ignore[arg-type]
                    priority="medium",  # type: ignore[arg-type]
                    sentiment="neutral",
                    urgency="medium",
                    confidence=0.0,
                    summary="Classification failed — requires human review.",
                    escalate_to_human=True,
                    escalation_reason=str(exc),
                )

        cost = _estimate_cost(model, total_input_tokens, total_output_tokens)
        duration = time.monotonic() - start_time

        root_span.set_attribute("llm.model", model)
        root_span.set_attribute("llm.tokens.input", total_input_tokens)
        root_span.set_attribute("llm.tokens.output", total_output_tokens)
        root_span.set_attribute("llm.cost_usd", cost)
        root_span.set_attribute("triage.category", classification.category.value)
        root_span.set_attribute("triage.priority", classification.priority.value)
        root_span.set_attribute("triage.confidence", classification.confidence)
        root_span.set_attribute("triage.escalated", classification.escalate_to_human)

        await emit("complete", {"confidence": classification.confidence, "cost_usd": cost})

        log.info(
            "triage_complete",
            category=classification.category.value,
            priority=classification.priority.value,
            confidence=classification.confidence,
            model=model,
            input_tokens=total_input_tokens,
            output_tokens=total_output_tokens,
            cost_usd=round(cost, 6),
            duration_s=round(duration, 3),
        )

        # Update Prometheus metrics
        try:
            from app.core.metrics import (
                triage_confidence,
                triage_cost_usd,
                triage_duration,
                triage_tokens,
                triage_total,
            )
            status_label = "escalated" if classification.escalate_to_human else "classified"
            triage_total.labels(status=status_label, category=classification.category.value).inc()
            triage_cost_usd.labels(model=model).inc(cost)
            triage_tokens.labels(model=model, token_type="input").inc(total_input_tokens)
            triage_tokens.labels(model=model, token_type="output").inc(total_output_tokens)
            triage_duration.observe(duration)
            triage_confidence.observe(classification.confidence)
        except Exception:
            pass  # Metrics are best-effort

        return TriageResult(
            classification=classification,
            events=events,
            prompt_version=PROMPT_VERSION,
            model_used=model,
            input_tokens=total_input_tokens,
            output_tokens=total_output_tokens,
            cost_usd=cost,
            tool_results=tool_results,
        )

    @staticmethod
    async def _run_tool(
        name: str,
        args: dict[str, Any],
        ticket_id: str,
        db: AsyncSession,
        embed_fn: Any,
        subject: str,
        body: str,
    ) -> str:
        ctx = dict(args, ticket_id=ticket_id, db=db, embed_fn=embed_fn, subject=subject, body=body)
        match name:
            case "lookup_order":
                return await lookup_order(**ctx)
            case "search_kb":
                return await search_kb(**ctx)
            case "escalate_human":
                return await escalate_human(**ctx)
            case _:
                return json.dumps({"error": f"Unknown tool: {name}"})
