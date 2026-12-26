"""Pass/fail thresholds for a load run.

Locust calls `check()` when a run ends; any violation sets a non-zero exit code
so CI fails. Thresholds come from environment variables so the same locustfile
serves a quick smoke run and a longer load run.
"""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Thresholds:
    p95_ms: float = 500.0
    max_fail_ratio: float = 0.01
    min_requests: int = 100

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Thresholds":
        env = dict(os.environ if env is None else env)
        return cls(
            p95_ms=float(env.get("SLO_P95_MS", cls.p95_ms)),
            max_fail_ratio=float(env.get("SLO_MAX_FAIL_RATIO", cls.max_fail_ratio)),
            min_requests=int(env.get("SLO_MIN_REQUESTS", cls.min_requests)),
        )


@dataclass(frozen=True)
class RunTotals:
    requests: int
    failures: int
    p95_ms: float

    @property
    def fail_ratio(self) -> float:
        return self.failures / self.requests if self.requests else 0.0


def check(totals: RunTotals, limits: Thresholds) -> list[str]:
    """Return a list of human-readable violations (empty means the run passed)."""
    problems = []
    if totals.requests < limits.min_requests:
        problems.append(
            f"only {totals.requests} requests were made (need at least {limits.min_requests})"
        )
    if totals.fail_ratio > limits.max_fail_ratio:
        problems.append(
            f"failure ratio {totals.fail_ratio:.2%} is above {limits.max_fail_ratio:.2%}"
        )
    if totals.p95_ms > limits.p95_ms:
        problems.append(f"p95 latency {totals.p95_ms:.0f} ms is above {limits.p95_ms:.0f} ms")
    return problems
