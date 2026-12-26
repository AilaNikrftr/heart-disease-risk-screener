"""Locust load and stress tests for the screener API.

Profiles (set LOAD_PROFILE):
  load   (default) - a steady user count set with -u/-r/-t on the command line.
                     The run fails if p95 latency or the failure ratio break the
                     SLO in slo.py.
  stress           - a step shape: add STEP_USERS users every STEP_SECONDS up to
                     MAX_USERS, then stop. Use with --csv and report.py to see
                     where latency starts to climb.

Every response is checked, not just its status code: a 201 with the wrong band
or a FHIR export that isn't a Bundle counts as a failure.
"""

from __future__ import annotations

import os
import random

from locust import HttpUser, LoadTestShape, between, events, task

from payloads import invalid_answers, valid_answers
from slo import RunTotals, Thresholds, check

BANDS = {"low", "moderate", "high"}


class ScreenerUser(HttpUser):
    """A clinic user: mostly submits screenings, sometimes reviews or exports them."""

    wait_time = between(0.2, 1.0)

    def on_start(self) -> None:
        self.rng = random.Random()
        self.created: list[int] = []

    @task(6)
    def submit_screening(self) -> None:
        with self.client.post(
            "/api/screenings", json=valid_answers(self.rng), name="POST /api/screenings",
            catch_response=True,
        ) as resp:
            if resp.status_code != 201:
                resp.failure(f"expected 201, got {resp.status_code}")
                return
            body = resp.json()
            if body.get("band") not in BANDS or not 0 <= body.get("score", -1) <= 1:
                resp.failure(f"bad result: band={body.get('band')} score={body.get('score')}")
            elif body["flagged"] != (body["score"] >= 0.5):
                resp.failure("flagged does not match score >= 0.5")
            else:
                self.created.append(body["id"])

    @task(2)
    def list_recent(self) -> None:
        with self.client.get(
            "/api/screenings?limit=20", name="GET /api/screenings", catch_response=True
        ) as resp:
            if resp.status_code != 200 or not isinstance(resp.json(), list):
                resp.failure(f"expected a 200 list, got {resp.status_code}")
            elif len(resp.json()) > 20:
                resp.failure("limit=20 returned more than 20 rows")

    @task(2)
    def export_fhir(self) -> None:
        if not self.created:
            return
        sid = self.rng.choice(self.created)
        with self.client.get(
            f"/api/screenings/{sid}/fhir", name="GET /api/screenings/[id]/fhir",
            catch_response=True,
        ) as resp:
            if resp.status_code != 200:
                resp.failure(f"expected 200, got {resp.status_code}")
            elif not resp.headers.get("content-type", "").startswith("application/fhir+json"):
                resp.failure("wrong content type for a FHIR export")
            elif resp.json().get("resourceType") != "Bundle":
                resp.failure("FHIR export is not a Bundle")

    @task(1)
    def submit_invalid(self) -> None:
        case, body = invalid_answers(self.rng)
        with self.client.post(
            "/api/screenings", json=body, name="POST /api/screenings (invalid)",
            catch_response=True,
        ) as resp:
            if resp.status_code == 422:
                resp.success()
            else:
                resp.failure(f"{case}: expected 422, got {resp.status_code}")

    @task(1)
    def delete_one(self) -> None:
        if not self.created:
            return
        sid = self.created.pop(self.rng.randrange(len(self.created)))
        with self.client.delete(
            f"/api/screenings/{sid}", name="DELETE /api/screenings/[id]", catch_response=True
        ) as resp:
            if resp.status_code != 204:
                resp.failure(f"expected 204, got {resp.status_code}")

    @task(1)
    def health(self) -> None:
        with self.client.get("/api/health", name="GET /api/health", catch_response=True) as resp:
            if resp.status_code != 200 or resp.json().get("model_loaded") is not True:
                resp.failure("health check failed or model not loaded")


def step_plan(step_users: int, step_seconds: int, max_users: int) -> list[tuple[int, int]]:
    """(end_time_seconds, users) for each step of the stress shape."""
    steps, users, end = [], step_users, step_seconds
    while users <= max_users:
        steps.append((end, users))
        users += step_users
        end += step_seconds
    return steps


if os.getenv("LOAD_PROFILE") == "stress":

    class StepStress(LoadTestShape):
        """Raise the user count in steps so each level gets its own latency window."""

        plan = step_plan(
            int(os.getenv("STEP_USERS", "10")),
            int(os.getenv("STEP_SECONDS", "20")),
            int(os.getenv("MAX_USERS", "80")),
        )

        def tick(self):
            elapsed = self.get_run_time()
            for end, users in self.plan:
                if elapsed < end:
                    return users, users  # spawn the whole step at once
            return None


@events.quitting.add_listener
def enforce_slo(environment, **_kwargs) -> None:
    if os.getenv("LOAD_PROFILE") == "stress":
        return  # stress runs are meant to find the limit, not to pass a threshold
    total = environment.stats.total
    totals = RunTotals(
        requests=total.num_requests,
        failures=total.num_failures,
        p95_ms=total.get_response_time_percentile(0.95) or 0.0,
    )
    problems = check(totals, Thresholds.from_env())
    for p in problems:
        print(f"SLO FAILED: {p}")
    if problems:
        environment.process_exit_code = 1
    else:
        print(
            f"SLO passed: {totals.requests} requests, {totals.fail_ratio:.2%} failed, "
            f"p95 {totals.p95_ms:.0f} ms"
        )
