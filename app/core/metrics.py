"""Prometheus metrics — counters and histograms for the triage pipeline."""
from prometheus_client import Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST
from fastapi import Response

triage_total = Counter(
    "agentops_triage_total",
    "Total triage jobs processed",
    ["status", "category"],
)

triage_cost_usd = Counter(
    "agentops_triage_cost_usd_total",
    "Cumulative LLM cost in USD",
    ["model"],
)

triage_tokens = Counter(
    "agentops_llm_tokens_total",
    "Total LLM tokens consumed",
    ["model", "token_type"],
)

triage_duration = Histogram(
    "agentops_triage_duration_seconds",
    "Triage job duration in seconds",
    buckets=[0.5, 1.0, 2.0, 5.0, 10.0, 30.0, 60.0],
)

triage_confidence = Histogram(
    "agentops_triage_confidence",
    "Agent confidence score distribution",
    buckets=[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.75, 0.8, 0.9, 1.0],
)


def metrics_response() -> Response:
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
