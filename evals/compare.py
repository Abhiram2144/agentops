"""Compare latest eval results against baseline and exit non-zero on regression.

Usage:
    py -3.12 -m evals.compare [--current PATH] [--baseline PATH] [--post-comment]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

RESULTS_DIR = Path(__file__).parent / "results"
DEFAULT_CURRENT = RESULTS_DIR / "latest.json"
DEFAULT_BASELINE = Path(__file__).parent / "baseline.json"


def _load_metrics(path: Path) -> dict:
    data = json.loads(path.read_text())
    # Support both bare metrics dict and {"metrics": ..., "results": ...}
    return data.get("metrics", data)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--current", default=str(DEFAULT_CURRENT))
    parser.add_argument("--baseline", default=str(DEFAULT_BASELINE))
    parser.add_argument(
        "--category-tolerance", type=float, default=0.02,
        help="Max allowed drop in category accuracy before regression (default 2%%)",
    )
    parser.add_argument(
        "--priority-tolerance", type=float, default=0.03,
        help="Max allowed drop in priority accuracy before regression (default 3%%)",
    )
    parser.add_argument(
        "--post-comment", action="store_true",
        help="Print GitHub PR comment markdown to stdout",
    )
    args = parser.parse_args()

    current_path = Path(args.current)
    baseline_path = Path(args.baseline)

    if not current_path.exists():
        print(f"ERROR: current results not found at {current_path}", file=sys.stderr)
        sys.exit(2)

    current = _load_metrics(current_path)
    baseline = _load_metrics(baseline_path) if baseline_path.exists() else None

    from evals.metrics import RegressionError, compare_to_baseline, format_pr_comment

    if args.post_comment:
        print(format_pr_comment(current, baseline))

    if baseline is None:
        print("No baseline found — skipping regression check (first run?)")
        sys.exit(0)

    try:
        compare_to_baseline(
            current=current,
            baseline=baseline,
            category_tolerance=args.category_tolerance,
            priority_tolerance=args.priority_tolerance,
        )
        print("No regressions detected.")
    except RegressionError as exc:
        print(f"REGRESSION DETECTED:\n{exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
