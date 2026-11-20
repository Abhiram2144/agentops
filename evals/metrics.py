"""Scoring and aggregation functions for eval runs — no LLM dependencies."""
from __future__ import annotations

import statistics
from typing import TypedDict


class LabelledTicket(TypedDict):
    id: str
    subject: str
    body: str
    expected_category: str
    expected_priority: str


class EvalResult(TypedDict):
    ticket_id: str
    expected_category: str
    expected_priority: str
    predicted_category: str
    predicted_priority: str
    confidence: float
    escalated: bool
    cost_usd: float
    latency_s: float
    correct_category: bool
    correct_priority: bool
    error: str | None


class EvalMetrics(TypedDict):
    category_accuracy: float
    priority_accuracy: float
    mean_cost_usd: float
    total_cost_usd: float
    mean_cost_gbp: float
    p50_latency_s: float
    p95_latency_s: float
    mean_confidence: float
    escalation_rate: float
    error_rate: float
    n_tickets: int
    per_category_accuracy: dict[str, float]
    per_priority_accuracy: dict[str, float]
    prompt_version: str
    model: str
    timestamp: str


# GBP/USD exchange rate — update periodically
_USD_TO_GBP = 0.79


def compute_metrics(
    results: list[EvalResult],
    prompt_version: str,
    model: str,
    timestamp: str,
) -> EvalMetrics:
    if not results:
        raise ValueError("No results to compute metrics from")

    n = len(results)
    successful = [r for r in results if r["error"] is None]

    category_correct = sum(1 for r in successful if r["correct_category"])
    priority_correct = sum(1 for r in successful if r["correct_priority"])
    n_ok = len(successful) or 1

    costs = [r["cost_usd"] for r in results]
    latencies = sorted(r["latency_s"] for r in successful) if successful else [0.0]
    p50_idx = int(len(latencies) * 0.50)
    p95_idx = int(len(latencies) * 0.95)

    # Per-category accuracy
    categories = {r["expected_category"] for r in results}
    per_cat: dict[str, float] = {}
    for cat in categories:
        cat_results = [r for r in successful if r["expected_category"] == cat]
        if cat_results:
            per_cat[cat] = sum(1 for r in cat_results if r["correct_category"]) / len(cat_results)

    # Per-priority accuracy
    priorities = {r["expected_priority"] for r in results}
    per_pri: dict[str, float] = {}
    for pri in priorities:
        pri_results = [r for r in successful if r["expected_priority"] == pri]
        if pri_results:
            per_pri[pri] = sum(1 for r in pri_results if r["correct_priority"]) / len(pri_results)

    total_cost = sum(costs)
    mean_cost = statistics.mean(costs) if costs else 0.0

    return EvalMetrics(
        category_accuracy=round(category_correct / n_ok, 4),
        priority_accuracy=round(priority_correct / n_ok, 4),
        mean_cost_usd=round(mean_cost, 6),
        total_cost_usd=round(total_cost, 6),
        mean_cost_gbp=round(mean_cost * _USD_TO_GBP, 6),
        p50_latency_s=round(latencies[p50_idx], 3),
        p95_latency_s=round(latencies[min(p95_idx, len(latencies) - 1)], 3),
        mean_confidence=round(statistics.mean(r["confidence"] for r in successful), 4) if successful else 0.0,
        escalation_rate=round(sum(1 for r in successful if r["escalated"]) / n_ok, 4),
        error_rate=round((n - len(successful)) / n, 4),
        n_tickets=n,
        per_category_accuracy=per_cat,
        per_priority_accuracy=per_pri,
        prompt_version=prompt_version,
        model=model,
        timestamp=timestamp,
    )


class RegressionError(Exception):
    pass


def compare_to_baseline(
    current: EvalMetrics,
    baseline: EvalMetrics,
    category_tolerance: float = 0.02,
    priority_tolerance: float = 0.03,
) -> list[str]:
    """Returns list of regression messages; raises RegressionError if any found."""
    regressions: list[str] = []

    cat_drop = baseline["category_accuracy"] - current["category_accuracy"]
    if cat_drop > category_tolerance:
        regressions.append(
            f"Category accuracy dropped {cat_drop:.1%} "
            f"(baseline {baseline['category_accuracy']:.1%} → current {current['category_accuracy']:.1%}, "
            f"tolerance {category_tolerance:.1%})"
        )

    pri_drop = baseline["priority_accuracy"] - current["priority_accuracy"]
    if pri_drop > priority_tolerance:
        regressions.append(
            f"Priority accuracy dropped {pri_drop:.1%} "
            f"(baseline {baseline['priority_accuracy']:.1%} → current {current['priority_accuracy']:.1%}, "
            f"tolerance {priority_tolerance:.1%})"
        )

    if regressions:
        raise RegressionError("\n".join(regressions))

    return []


def format_pr_comment(current: EvalMetrics, baseline: EvalMetrics | None = None) -> str:
    """Formats a GitHub PR comment table with eval results."""
    lines = [
        "## AgentOps Eval Results",
        "",
        f"**Model:** `{current['model']}` | **Prompt:** `{current['prompt_version']}` | **Tickets:** {current['n_tickets']}",
        "",
        "| Metric | Current | Baseline | Δ |",
        "|--------|---------|----------|---|",
    ]

    def row(name: str, key: str, fmt: str = ".1%", higher_is_better: bool = True) -> str:
        cur_val = current[key]  # type: ignore[literal-required]
        cur_str = format(cur_val, fmt)
        if baseline:
            base_val = baseline[key]  # type: ignore[literal-required]
            base_str = format(base_val, fmt)
            delta = cur_val - base_val  # type: ignore[operator]
            delta_str = f"{delta:+.1%}" if "%" in fmt else f"{delta:+.4f}"
            emoji = ("🟢" if delta >= 0 else "🔴") if higher_is_better else ("🟢" if delta <= 0 else "🔴")
            return f"| {name} | {cur_str} | {base_str} | {emoji} {delta_str} |"
        return f"| {name} | {cur_str} | — | — |"

    lines += [
        row("Category Accuracy", "category_accuracy"),
        row("Priority Accuracy", "priority_accuracy"),
        row("Mean Confidence", "mean_confidence"),
        row("Escalation Rate", "escalation_rate", higher_is_better=False),
        row("Error Rate", "error_rate", higher_is_better=False),
        row("Mean Cost (USD)", "mean_cost_usd", fmt=".5f", higher_is_better=False),
        row("Mean Cost (GBP)", "mean_cost_gbp", fmt=".5f", higher_is_better=False),
        row("p50 Latency (s)", "p50_latency_s", fmt=".2f", higher_is_better=False),
        row("p95 Latency (s)", "p95_latency_s", fmt=".2f", higher_is_better=False),
        "",
        "### Per-Category Accuracy",
        "",
        "| Category | Accuracy |",
        "|----------|----------|",
    ]
    for cat, acc in sorted(current["per_category_accuracy"].items()):
        lines.append(f"| {cat} | {acc:.1%} |")

    lines += ["", f"*Run at {current['timestamp']}*"]
    return "\n".join(lines)
