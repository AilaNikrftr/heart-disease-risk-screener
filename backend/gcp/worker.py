"""Handle one "a CSV landed in the incoming bucket" event.

Delivery from Pub/Sub is at-least-once, so the same event can arrive twice (or
arrive again after we crashed half-way). The handler is written so that's safe:

* The output name is derived from the input object *and its generation*, so a
  re-upload of the same file name gets a new result, but a redelivery of the same
  upload maps to the same result object.
* The result is written with ``if_generation_match=0`` ("only if it doesn't exist
  yet"). A duplicate delivery hits a 412 and is treated as already done.
* The "done" event is published after the write, and published again on a
  duplicate, so a crash between the two steps can't lose it. Subscribers should
  de-duplicate on ``output_uri``.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from pathlib import PurePosixPath

from google.api_core import exceptions as gexc
from google.cloud import pubsub_v1, storage

from app.predictor import Predictor

from .scoring import BadInput, score_csv

log = logging.getLogger(__name__)

INCOMING_PREFIX = "incoming/"
RESULTS_PREFIX = "results/"
MAX_INPUT_BYTES = 20 * 1024 * 1024


@dataclass
class Outcome:
    status: str  # "scored", "duplicate", "ignored" or "failed"
    input_uri: str
    output_uri: str | None = None
    rows: int = 0
    scored: int = 0
    rejected: int = 0
    reason: str | None = None


def output_name(object_name: str, generation: str) -> str:
    stem = PurePosixPath(object_name[len(INCOMING_PREFIX):]).with_suffix("")
    return f"{RESULTS_PREFIX}{stem}.{generation}.csv"


class BatchWorker:
    def __init__(
        self,
        storage_client: storage.Client,
        publisher: pubsub_v1.PublisherClient,
        predictor: Predictor,
        results_bucket: str,
        done_topic: str,
    ):
        self.storage = storage_client
        self.publisher = publisher
        self.predictor = predictor
        self.results_bucket = results_bucket
        self.done_topic = done_topic

    def handle(self, attributes: dict[str, str]) -> Outcome:
        """Process a Cloud Storage notification (its Pub/Sub message attributes).

        Raises google.api_core exceptions for transient failures so the caller can
        nack and let Pub/Sub retry. Everything else returns an Outcome to ack.
        """
        bucket = attributes.get("bucketId", "")
        name = attributes.get("objectId", "")
        generation = attributes.get("objectGeneration", "")
        uri = f"gs://{bucket}/{name}"

        if attributes.get("eventType") != "OBJECT_FINALIZE":
            return Outcome("ignored", uri, reason=f"event {attributes.get('eventType')!r}")
        if not (bucket and generation and name.startswith(INCOMING_PREFIX) and name.lower().endswith(".csv")):
            return Outcome("ignored", uri, reason="not a CSV under incoming/")

        out_name = output_name(name, generation)
        out_uri = f"gs://{self.results_bucket}/{out_name}"

        try:
            blob = self.storage.bucket(bucket).get_blob(name, generation=int(generation))
        except gexc.NotFound:
            blob = None
        if blob is None:
            return self._finish(Outcome("failed", uri, reason="object generation no longer exists"))
        if (blob.size or 0) > MAX_INPUT_BYTES:
            return self._finish(Outcome("failed", uri, reason=f"file is larger than {MAX_INPUT_BYTES} bytes"))

        try:
            text = blob.download_as_bytes().decode("utf-8-sig")
            result = score_csv(text, self.predictor)
        except (UnicodeDecodeError, BadInput) as exc:
            return self._finish(Outcome("failed", uri, reason=str(exc)))

        outcome = Outcome("scored", uri, out_uri, result.rows, result.scored, result.rejected)
        target = self.storage.bucket(self.results_bucket).blob(out_name)
        target.metadata = {"source": uri, "rows": str(result.rows)}
        try:
            target.upload_from_string(result.csv_text, content_type="text/csv", if_generation_match=0)
        except gexc.PreconditionFailed:
            log.info("result already written for %s, treating as a duplicate delivery", uri)
            outcome.status = "duplicate"

        return self._finish(outcome)

    def _finish(self, outcome: Outcome) -> Outcome:
        body = json.dumps(asdict(outcome)).encode()
        future = self.publisher.publish(
            self.done_topic, body, status=outcome.status, input_uri=outcome.input_uri
        )
        future.result(timeout=30)
        return outcome
