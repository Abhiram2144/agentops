"""Unit tests for eval scoring logic — no LLM calls."""
from __future__ import annotations

import pytest

from evals.metrics import (
    EvalMetrics,
    EvalResult,
    RegressionError,
    compare_to_baseline,
    compute_metrics,
    format_pr_comment,
)


def _make_result(
    ticket_id: str = "t001",
    expected_category: str = "billing",
    expected_priority: str = "high",
    predicted_category: str = "billing",
    predicted_priority: str = "high",
    confidence: float = 0.9,
    escalated: bool = False,
    cost_usd: float = 0.0001,
    latency_s: float = 1.5,
    error: str | None = None,
) -> EvalResult:
    correct_cat = predicted_category == expected_category
    correct_pri = predicted_priority == expected_priority
    if error is not None:
        correct_cat = False
        correct_pri = False
    return EvalResult(
        ticket_id=ticket_id,
        expected_category=expected_category,
        expected_priority=expected_priority,
        predicted_category=predicted_category,
        predicted_priority=predicted_priority,
        confidence=confidence,
        escalated=escalated,
        cost_usd=cost_usd,
        latency_s=latency_s,
        correct_category=correct_cat,
        correct_priority=correct_pri,
        error=error,
    )


def _make_metrics(**overrides) -> EvalMetrics:
    base: EvalMetrics = EvalMetrics(
        category_accuracy=0.9,
        priority_accuracy=0.85,
        mean_cost_usd=0.0001,
        total_cost_usd=0.02,
        mean_cost_gbp=0.000079,
        p50_latency_s=1.5,
        p95_latency_s=4.0,
        mean_confidence=0.88,
        escalation_rate=0.05,
        error_rate=0.0,
        n_tickets=200,
        per_category_accuracy={"billing": 0.9, "technical": 0.9},
        per_priority_accuracy={"high": 0.85, "low": 0.85},
        prompt_version="v1",
        model="gpt-4o-mini",
        timestamp="2026-01-01T00:00:00+00:00",
    )
    base.update(overrides)  # type: ignore[attr-defined]
    return base


class TestComputeMetrics:
    def test_perfect_results(self):
        results = [_make_result(ticket_id=f"t{i:03d}") for i in range(10)]
        m = compute_metrics(results, "v1", "gpt-4o-mini", "2026-01-01T00:00:00+00:00")
        assert m["category_accuracy"] == 1.0
        assert m["priority_accuracy"] == 1.0
        assert m["error_rate"] == 0.0
        assert m["n_tickets"] == 10

    def test_all_wrong(self):
        results = [
            _make_result(ticket_id=f"t{i:03d}", predicted_category="general", predicted_priority="low")
            for i in range(5)
        ]
        m = compute_metrics(results, "v1", "gpt-4o-mini", "ts")
        assert m["category_accuracy"] == 0.0
        assert m["priority_accuracy"] == 0.0

    def test_error_tickets_excluded_from_accuracy(self):
        ok = _make_result(ticket_id="t001")
        err = _make_result(ticket_id="t002", error="timeout")
        m = compute_metrics([ok, err], "v1", "gpt-4o-mini", "ts")
        assert m["error_rate"] == 0.5
        assert m["category_accuracy"] == 1.0  # 1/1 successful

    def test_gbp_conversion(self):
        results = [_make_result(cost_usd=1.0)]
        m = compute_metrics(results, "v1", "gpt-4o-mini", "ts")
        assert abs(m["mean_cost_gbp"] - 0.79) < 0.001

    def test_latency_percentiles(self):
        results = [_make_result(ticket_id=f"t{i:03d}", latency_s=float(i + 1)) for i in range(20)]
        m = compute_metrics(results, "v1", "gpt-4o-mini", "ts")
        assert m["p50_latency_s"] <= m["p95_latency_s"]

    def test_per_category_accuracy(self):
        billing_ok = _make_result(ticket_id="b001", expected_category="billing", predicted_category="billing")
        billing_wrong = _make_result(ticket_id="b002", expected_category="billing", predicted_category="general")
        tech_ok = _make_result(ticket_id="t001", expected_category="technical", predicted_category="technical")
        m = compute_metrics([billing_ok, billing_wrong, tech_ok], "v1", "gpt-4o-mini", "ts")
        assert m["per_category_accuracy"]["billing"] == 0.5
        assert m["per_category_accuracy"]["technical"] == 1.0

    def test_escalation_rate(self):
        results = [
            _make_result(ticket_id=f"t{i:03d}", escalated=(i % 4 == 0))
            for i in range(8)
        ]
        m = compute_metrics(results, "v1", "gpt-4o-mini", "ts")
        assert m["escalation_rate"] == pytest.approx(0.25, abs=0.01)

    def test_raises_on_empty(self):
        with pytest.raises(ValueError, match="No results"):
            compute_metrics([], "v1", "gpt-4o-mini", "ts")

    def test_mean_confidence_excludes_errors(self):
        ok = _make_result(ticket_id="t001", confidence=0.9)
        err = _make_result(ticket_id="t002", confidence=0.0, error="failed")
        m = compute_metrics([ok, err], "v1", "gpt-4o-mini", "ts")
        assert m["mean_confidence"] == pytest.approx(0.9, abs=0.001)


class TestCompareToBaseline:
    def test_no_regression(self):
        current = _make_metrics(category_accuracy=0.9, priority_accuracy=0.85)
        baseline = _make_metrics(category_accuracy=0.9, priority_accuracy=0.85)
        regressions = compare_to_baseline(current, baseline)
        assert regressions == []

    def test_improvement_is_not_a_regression(self):
        current = _make_metrics(category_accuracy=0.95, priority_accuracy=0.90)
        baseline = _make_metrics(category_accuracy=0.9, priority_accuracy=0.85)
        regressions = compare_to_baseline(current, baseline)
        assert regressions == []

    def test_category_regression_raises(self):
        current = _make_metrics(category_accuracy=0.80)
        baseline = _make_metrics(category_accuracy=0.90)
        with pytest.raises(RegressionError, match="Category accuracy"):
            compare_to_baseline(current, baseline)

    def test_priority_regression_raises(self):
        current = _make_metrics(priority_accuracy=0.75)
        baseline = _make_metrics(priority_accuracy=0.85)
        with pytest.raises(RegressionError, match="Priority accuracy"):
            compare_to_baseline(current, baseline)

    def test_within_tolerance_does_not_raise(self):
        current = _make_metrics(category_accuracy=0.891)
        baseline = _make_metrics(category_accuracy=0.9)
        regressions = compare_to_baseline(current, baseline, category_tolerance=0.02)
        assert regressions == []

    def test_custom_tolerance(self):
        current = _make_metrics(category_accuracy=0.80)
        baseline = _make_metrics(category_accuracy=0.9)
        with pytest.raises(RegressionError):
            compare_to_baseline(current, baseline, category_tolerance=0.05)

    def test_both_regressions_included_in_message(self):
        current = _make_metrics(category_accuracy=0.70, priority_accuracy=0.60)
        baseline = _make_metrics(category_accuracy=0.90, priority_accuracy=0.85)
        with pytest.raises(RegressionError) as exc_info:
            compare_to_baseline(current, baseline)
        msg = str(exc_info.value)
        assert "Category" in msg
        assert "Priority" in msg


class TestFormatPrComment:
    def test_no_baseline(self):
        m = _make_metrics()
        comment = format_pr_comment(m)
        assert "AgentOps Eval Results" in comment
        assert "—" in comment  # no baseline columns show dashes

    def test_with_baseline(self):
        current = _make_metrics(category_accuracy=0.95)
        baseline = _make_metrics(category_accuracy=0.90)
        comment = format_pr_comment(current, baseline)
        assert "🟢" in comment
        assert "+5.0%" in comment or "5.0%" in comment

    def test_regression_shows_red(self):
        current = _make_metrics(category_accuracy=0.80)
        baseline = _make_metrics(category_accuracy=0.90)
        comment = format_pr_comment(current, baseline)
        assert "🔴" in comment

    def test_per_category_section_present(self):
        m = _make_metrics()
        comment = format_pr_comment(m)
        assert "Per-Category Accuracy" in comment
        assert "billing" in comment
