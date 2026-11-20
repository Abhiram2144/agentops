"""Eval runner — runs the triage agent over the golden dataset and writes results.

Usage:
    py -3.12 -m evals.run [--limit N] [--out PATH] [--prompt-version V]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from app.core.config import settings

FIXTURES = Path(__file__).parent / "fixtures" / "tickets.jsonl"
DEFAULT_OUT = Path(__file__).parent / "results" / "latest.json"


def _load_tickets(limit: int | None = None) -> list[dict]:
    tickets = []
    with open(FIXTURES) as f:
        for line in f:
            line = line.strip()
            if line:
                tickets.append(json.loads(line))
    return tickets[:limit] if limit else tickets


async def _run_one(ticket: dict) -> dict:
    """Triage a single ticket and return an EvalResult-shaped dict."""
    from app.agent.triage_agent import TriageAgent

    agent = TriageAgent()
    t0 = time.monotonic()
    error: str | None = None
    predicted_category = ""
    predicted_priority = ""
    confidence = 0.0
    escalated = False
    cost_usd = 0.0

    try:
        result = await agent.triage(
            ticket_id=ticket["id"],
            subject=ticket["subject"],
            body=ticket["body"],
        )
        clf = result.classification
        predicted_category = clf.category.value
        predicted_priority = clf.priority.value
        confidence = clf.confidence
        escalated = clf.escalate_to_human
        cost_usd = result.cost_usd
    except Exception as exc:  # noqa: BLE001
        error = str(exc)

    latency_s = time.monotonic() - t0

    return {
        "ticket_id": ticket["id"],
        "expected_category": ticket["expected_category"],
        "expected_priority": ticket["expected_priority"],
        "predicted_category": predicted_category,
        "predicted_priority": predicted_priority,
        "confidence": confidence,
        "escalated": escalated,
        "cost_usd": cost_usd,
        "latency_s": round(latency_s, 3),
        "correct_category": predicted_category == ticket["expected_category"],
        "correct_priority": predicted_priority == ticket["expected_priority"],
        "error": error,
    }


async def _run_all(
    tickets: list[dict],
    concurrency: int = 5,
) -> list[dict]:
    sem = asyncio.Semaphore(concurrency)
    results: list[dict] = []
    total = len(tickets)

    async def bounded(t: dict, idx: int) -> dict:
        async with sem:
            print(f"[{idx+1}/{total}] {t['id']} …", flush=True)
            r = await _run_one(t)
            status = "ok" if r["error"] is None else f"ERR: {r['error'][:60]}"
            print(f"  → {status}", flush=True)
            return r

    tasks = [bounded(t, i) for i, t in enumerate(tickets)]
    results = await asyncio.gather(*tasks)
    return list(results)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=None, help="Cap number of tickets")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="Output JSON path")
    parser.add_argument("--prompt-version", default="v1", help="Prompt version label")
    parser.add_argument("--concurrency", type=int, default=5, help="Max parallel calls")
    args = parser.parse_args()

    if not settings.openai_api_key:
        raise SystemExit("OPENAI_API_KEY is not set — cannot run evals against live LLM")

    tickets = _load_tickets(args.limit)
    print(f"Running evals on {len(tickets)} tickets …\n")

    results = asyncio.run(_run_all(tickets, concurrency=args.concurrency))

    from evals.metrics import compute_metrics

    timestamp = datetime.now(timezone.utc).isoformat()
    metrics = compute_metrics(
        results=results,
        prompt_version=args.prompt_version,
        model=settings.llm_primary_model,
        timestamp=timestamp,
    )

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"metrics": metrics, "results": results}
    out_path.write_text(json.dumps(payload, indent=2))

    print(f"\nResults written to {out_path}")
    print(f"Category accuracy : {metrics['category_accuracy']:.1%}")
    print(f"Priority accuracy : {metrics['priority_accuracy']:.1%}")
    print(f"Total cost (USD)  : ${metrics['total_cost_usd']:.4f}")
    print(f"p50 latency       : {metrics['p50_latency_s']:.2f}s")
    print(f"Error rate        : {metrics['error_rate']:.1%}")


if __name__ == "__main__":
    main()
