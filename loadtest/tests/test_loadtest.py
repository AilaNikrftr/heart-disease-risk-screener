"""Unit tests for the load-test helpers. They don't start Locust or the API;
the CI `api-tests` job does that."""

from __future__ import annotations

import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.schemas import ScreeningInput  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from locustfile import step_plan  # noqa: E402
from payloads import invalid_answers, valid_answers  # noqa: E402
from report import Step, capacity, summarise, to_markdown  # noqa: E402
from slo import RunTotals, Thresholds, check  # noqa: E402


@pytest.mark.parametrize("seed", range(200))
def test_valid_answers_pass_the_api_schema(seed):
    ScreeningInput(**valid_answers(random.Random(seed)))


@pytest.mark.parametrize("seed", range(200))
def test_invalid_answers_fail_the_api_schema(seed):
    case, body = invalid_answers(random.Random(seed))
    with pytest.raises(ValidationError):
        ScreeningInput(**body)


def test_every_invalid_case_is_generated():
    rng = random.Random(1)
    cases = {invalid_answers(rng)[0] for _ in range(300)}
    assert cases == {"age_too_low", "bmi_out_of_range", "diastolic_not_below_systolic",
                     "hdl_not_below_total", "unknown_field", "missing_field"}


def test_slo_passes_a_healthy_run():
    assert check(RunTotals(1000, 2, 120.0), Thresholds()) == []


def test_slo_reports_each_violation():
    problems = check(RunTotals(50, 5, 900.0), Thresholds(p95_ms=500, max_fail_ratio=0.01,
                                                          min_requests=100))
    assert len(problems) == 3
    assert any("p95" in p for p in problems)
    assert any("failure ratio 10.00%" in p for p in problems)


def test_thresholds_read_from_env():
    t = Thresholds.from_env({"SLO_P95_MS": "250", "SLO_MAX_FAIL_RATIO": "0",
                             "SLO_MIN_REQUESTS": "10"})
    assert t == Thresholds(p95_ms=250, max_fail_ratio=0, min_requests=10)


def test_step_plan():
    assert step_plan(10, 20, 40) == [(20, 10), (40, 20), (60, 30), (80, 40)]


def _row(users, rps, p95, fails=0.0, name="Aggregated", p99=None):
    row = {"Name": name, "User Count": str(users), "Requests/s": str(rps),
           "95%": str(p95), "Failures/s": str(fails)}
    if p99 is not None:
        row["99%"] = str(p99)
    return row


def test_summarise_groups_by_user_level_and_skips_warmup():
    rows = [_row(0, 0, "N/A")]
    rows += [_row(10, 1, 900)] * 3 + [_row(10, 20, 40)] * 5          # warm-up spike ignored
    rows += [_row(20, 5, 900)] * 3 + [_row(20, 38, 60)] * 5
    rows += [_row(20, 99, 1, name="POST /api/screenings")]          # per-endpoint rows ignored
    steps = summarise(rows)
    assert steps == [Step(10, 20.0, 40.0, 0.0), Step(20, 38.0, 60.0, 0.0)]


def test_summarise_ignores_na_values():
    rows = [_row(10, "N/A", "N/A")] * 4 + [_row(10, 12, 30)] * 4
    assert summarise(rows) == [Step(10, 12.0, 30.0, 0.0)]


def test_capacity_stops_at_the_first_broken_step():
    steps = [Step(10, 20, 40, 0), Step(20, 38, 90, 0), Step(30, 41, 700, 0),
             Step(40, 40, 300, 0)]  # a lucky later step doesn't count
    assert capacity(steps, 500).users == 20


def test_capacity_counts_failures_as_broken():
    assert capacity([Step(10, 20, 40, 0.5)], 500) is None


def test_markdown_names_the_capacity():
    md = to_markdown([Step(10, 20, 40, 0), Step(20, 38, 90, 0)], 500)
    assert "| 20 | 38.0 | 90 | - | 0.00 |" in md
    assert "**20 users, 38.0 requests/s**" in md


def test_worst_p99_window_is_kept():
    rows = [_row(10, 20, 40, p99=60)] * 4 + [_row(10, 20, 40, p99=5000)] + [_row(10, 20, 40, p99=70)] * 2
    (step,) = summarise(rows)
    assert step.p95_ms == 40 and step.p99_ms == 5000
    assert "| 10 | 20.0 | 40 | 5000 | 0.00 |" in to_markdown([step], 500)
