"""Score a CSV of screening answers. Pure functions: no cloud calls, easy to test."""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass

from pydantic import ValidationError

from app.predictor import Predictor
from app.schemas import ScreeningInput

INPUT_COLUMNS = list(ScreeningInput.model_fields)
OUTPUT_COLUMNS = ["row", *INPUT_COLUMNS, "status", "score", "band", "flagged", "top_factor", "error"]
MAX_ROWS = 50_000


class BadInput(ValueError):
    """The file itself is unusable (not CSV, missing columns, too big). Retrying won't help."""


@dataclass
class ScoredFile:
    csv_text: str
    rows: int
    scored: int
    rejected: int


def _error_text(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors():
        where = ".".join(str(p) for p in err["loc"]) or "row"
        parts.append(f"{where}: {err['msg']}")
    return "; ".join(parts)


def score_csv(text: str, predictor: Predictor) -> ScoredFile:
    """Score every row. A bad row is reported in the output, it doesn't fail the whole file."""
    reader = csv.DictReader(io.StringIO(text))
    header = [h.strip() for h in (reader.fieldnames or [])]
    missing = [c for c in INPUT_COLUMNS if c not in header]
    if missing:
        raise BadInput(f"missing columns: {', '.join(missing)}")
    reader.fieldnames = header

    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=OUTPUT_COLUMNS, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()

    rows = scored = 0
    for rows, raw in enumerate(reader, start=1):
        if rows > MAX_ROWS:
            raise BadInput(f"more than {MAX_ROWS} rows; split the file")
        values = {c: (raw.get(c) or "").strip() for c in INPUT_COLUMNS}
        record = {"row": rows, **values}
        try:
            answers = ScreeningInput.model_validate(values)
        except ValidationError as exc:
            writer.writerow({**record, "status": "rejected", "error": _error_text(exc)})
            continue

        prediction = predictor.predict(answers.to_features())
        top = prediction.top_factors[0]["label"] if prediction.top_factors else ""
        writer.writerow(
            {
                **record,
                "status": "scored",
                "score": f"{prediction.score:.3f}",
                "band": prediction.band,
                "flagged": str(prediction.flagged).lower(),
                "top_factor": top,
            }
        )
        scored += 1

    return ScoredFile(out.getvalue(), rows, scored, rows - scored)
