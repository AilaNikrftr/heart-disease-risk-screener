"""Summarise a stress run: throughput and latency at each user level.

Usage:
    python report.py results/stress_stats_history.csv [--p95-ms 500] >> "$GITHUB_STEP_SUMMARY"

Locust's `--csv` history has one "Aggregated" row every second or so. Its
percentile columns cover a short rolling window, so rows from one step describe
that step's latency. The first rows of each step are skipped while new users
ramp up. p95 is the median over the step's windows; p99 is the worst window,
so short stalls (for example SQLite write locks) stay visible.
"""

from __future__ import annotations

import argparse
import csv
import statistics
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Step:
    users: int
    rps: float
    p95_ms: float
    failures_per_s: float
    p99_ms: float | None = None


def _num(value: str) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None  # Locust writes "N/A" before the first response


def summarise(rows: list[dict[str, str]], warmup_rows: int = 3) -> list[Step]:
    by_users: dict[int, list[dict[str, str]]] = {}
    for row in rows:
        if row.get("Name") != "Aggregated":
            continue
        users = int(float(row["User Count"]))
        if users > 0:
            by_users.setdefault(users, []).append(row)

    steps = []
    for users in sorted(by_users):
        window = by_users[users]
        window = window[warmup_rows:] if len(window) > warmup_rows else window
        rps = [v for r in window if (v := _num(r["Requests/s"])) is not None]
        p95 = [v for r in window if (v := _num(r["95%"])) is not None]
        fails = [v for r in window if (v := _num(r["Failures/s"])) is not None]
        p99 = [v for r in window if (v := _num(r.get("99%"))) is not None]
        if not rps or not p95:
            continue
        steps.append(
            Step(
                users=users,
                rps=statistics.mean(rps),
                p95_ms=statistics.median(p95),
                failures_per_s=statistics.mean(fails) if fails else 0.0,
                p99_ms=max(p99) if p99 else None,
            )
        )
    return steps


def capacity(steps: list[Step], p95_ms: float) -> Step | None:
    """The highest user level that still met the latency target with no failures."""
    ok = None
    for step in steps:
        if step.p95_ms <= p95_ms and step.failures_per_s == 0:
            ok = step
        else:
            break  # once a level breaks the target, higher levels don't count
    return ok


def to_markdown(steps: list[Step], p95_ms: float) -> str:
    lines = [
        "### Stress test (step load)",
        "",
        "| Users | Requests/s | p95 (ms) | worst p99 (ms) | Failures/s |",
        "|---:|---:|---:|---:|---:|",
    ]
    lines += [
        f"| {s.users} | {s.rps:.1f} | {s.p95_ms:.0f} | "
        f"{'-' if s.p99_ms is None else f'{s.p99_ms:.0f}'} | {s.failures_per_s:.2f} |"
        for s in steps
    ]
    best = capacity(steps, p95_ms)
    lines.append("")
    if best is None:
        lines.append(f"No step met p95 <= {p95_ms:.0f} ms with zero failures.")
    else:
        lines.append(
            f"Capacity at p95 <= {p95_ms:.0f} ms with zero failures: "
            f"**{best.users} users, {best.rps:.1f} requests/s**."
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("history_csv", type=Path)
    parser.add_argument("--p95-ms", type=float, default=500.0)
    args = parser.parse_args()
    with args.history_csv.open(newline="") as f:
        steps = summarise(list(csv.DictReader(f)))
    print(to_markdown(steps, args.p95_ms))


if __name__ == "__main__":
    main()
