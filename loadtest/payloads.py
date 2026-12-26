"""Request bodies for the load tests.

Valid bodies follow the same rules as `ScreeningInput` in the backend (ranges,
diastolic below systolic, HDL below total cholesterol), so every POST under load
should return 201. Invalid bodies each break exactly one rule, so the API is
expected to answer 422 for them.
"""

from __future__ import annotations

import random
from typing import Any


def valid_answers(rng: random.Random) -> dict[str, Any]:
    """A plausible adult screening, drawn so the model sees a spread of risk bands."""
    systolic = round(rng.uniform(95, 190), 1)
    diastolic = round(rng.uniform(50, min(110, systolic - 10)), 1)
    total = round(rng.uniform(120, 320), 1)
    hdl = round(rng.uniform(25, min(95, total - 20)), 1)
    return {
        "age": rng.randint(20, 90),
        "sex": rng.choice(["male", "female"]),
        "bmi": round(rng.uniform(17, 45), 1),
        "systolic_bp": systolic,
        "diastolic_bp": diastolic,
        "total_cholesterol": total,
        "hdl_cholesterol": hdl,
        "current_smoker": rng.random() < 0.2,
        "diabetes": rng.random() < 0.12,
    }


def invalid_answers(rng: random.Random) -> tuple[str, dict[str, Any]]:
    """A body that breaks one validation rule, with a short name for the rule."""
    body = valid_answers(rng)
    case = rng.choice(["age_too_low", "bmi_out_of_range", "diastolic_not_below_systolic",
                       "hdl_not_below_total", "unknown_field", "missing_field"])
    if case == "age_too_low":
        body["age"] = 19
    elif case == "bmi_out_of_range":
        body["bmi"] = 250
    elif case == "diastolic_not_below_systolic":
        body["diastolic_bp"] = body["systolic_bp"]
    elif case == "hdl_not_below_total":
        body["hdl_cholesterol"] = body["total_cholesterol"] + 1
    elif case == "unknown_field":
        body["notes"] = "extra"
    else:
        del body["sex"]
    return case, body
