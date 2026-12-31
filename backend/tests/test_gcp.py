"""Batch scoring on GCP, tested against the Cloud Storage and Pub/Sub emulators.

Start them with `docker compose -f gcp/emulators.compose.yml up -d` and set
STORAGE_EMULATOR_HOST=http://localhost:4443 and PUBSUB_EMULATOR_HOST=localhost:8085.
Without the emulators these tests skip, unless GCP_EMULATORS_REQUIRED=1 (CI sets
it) in which case they fail, so CI can't pass by silently skipping them.
"""

from __future__ import annotations

import csv
import io
import json
import os
import uuid

import pytest
from fastapi.testclient import TestClient
from google.api_core import exceptions as gexc

from app.predictor import Predictor
from gcp.push_app import create_push_app
from gcp.scoring import INPUT_COLUMNS, BadInput, score_csv
from gcp.worker import BatchWorker, output_name

PROJECT = "test-project"
EMULATORS = bool(os.getenv("STORAGE_EMULATOR_HOST") and os.getenv("PUBSUB_EMULATOR_HOST"))

if os.getenv("GCP_EMULATORS_REQUIRED") == "1" and not EMULATORS:
    raise RuntimeError("GCP_EMULATORS_REQUIRED=1 but STORAGE_EMULATOR_HOST / PUBSUB_EMULATOR_HOST are not set")

needs_emulators = pytest.mark.skipif(not EMULATORS, reason="GCS / Pub/Sub emulators not configured")


def make_csv(rows: list[dict], columns: list[str] = INPUT_COLUMNS) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


@pytest.fixture
def predictor(trained_model) -> Predictor:
    return Predictor(trained_model[0])


# ---------- pure scoring (no emulators) ----------


def test_score_csv_scores_good_rows_and_reports_bad_ones(predictor, healthy_answers, risky_answers):
    bad = {**healthy_answers, "systolic_bp": 60, "sex": "unknown"}
    text = make_csv([healthy_answers, risky_answers, bad])

    result = score_csv(text, predictor)

    assert (result.rows, result.scored, result.rejected) == (3, 2, 1)
    out = list(csv.DictReader(io.StringIO(result.csv_text)))
    assert [r["status"] for r in out] == ["scored", "scored", "rejected"]
    assert float(out[1]["score"]) > float(out[0]["score"])
    assert out[1]["band"] in {"moderate", "high"}
    assert "systolic_bp" in out[2]["error"] and "sex" in out[2]["error"]
    assert out[2]["score"] == ""


def test_score_csv_rejects_a_file_missing_columns(predictor):
    with pytest.raises(BadInput, match="hdl_cholesterol"):
        score_csv("age,sex\n50,male\n", predictor)


def test_output_name_is_tied_to_the_input_generation():
    assert output_name("incoming/2031/cohort-a.csv", "17") == "results/2031/cohort-a.17.csv"


# ---------- worker against the emulators ----------


@pytest.fixture
def gcp(predictor):
    from google.cloud import pubsub_v1

    from gcp.clients import publisher_client, storage_client

    suffix = uuid.uuid4().hex[:8]
    gcs = storage_client(PROJECT)
    incoming = gcs.create_bucket(f"incoming-{suffix}")
    results = gcs.create_bucket(f"results-{suffix}")

    publisher = publisher_client()
    subscriber = pubsub_v1.SubscriberClient()
    topic = publisher.topic_path(PROJECT, f"batch-done-{suffix}")
    sub = subscriber.subscription_path(PROJECT, f"batch-done-test-{suffix}")
    publisher.create_topic(name=topic)
    subscriber.create_subscription(name=sub, topic=topic)

    worker = BatchWorker(gcs, publisher, predictor, results.name, topic)

    def upload(name: str, text: str) -> dict:
        blob = incoming.blob(name)
        blob.upload_from_string(text, content_type="text/csv")
        # The attributes Cloud Storage puts on its Pub/Sub notifications.
        return {
            "eventType": "OBJECT_FINALIZE",
            "bucketId": incoming.name,
            "objectId": name,
            "objectGeneration": str(blob.generation),
        }

    def done_events(expected: int) -> list[dict]:
        events: list[dict] = []
        for _ in range(10):
            resp = subscriber.pull(request={"subscription": sub, "max_messages": 10}, timeout=10)
            if resp.received_messages:
                subscriber.acknowledge(request={"subscription": sub, "ack_ids": [m.ack_id for m in resp.received_messages]})
                events += [
                    {**json.loads(m.message.data), "attrs": dict(m.message.attributes)} for m in resp.received_messages
                ]
            if len(events) >= expected:
                break
        return events

    yield type("Gcp", (), {"worker": worker, "results": results, "incoming": incoming, "upload": upload, "done_events": done_events})

    subscriber.delete_subscription(subscription=sub)
    publisher.delete_topic(topic=topic)
    subscriber.close()


@needs_emulators
def test_csv_upload_is_scored_into_the_results_bucket(gcp, healthy_answers, risky_answers):
    attrs = gcp.upload("incoming/cohort-a.csv", make_csv([healthy_answers, risky_answers]))

    outcome = gcp.worker.handle(attrs)

    assert outcome.status == "scored"
    assert (outcome.rows, outcome.scored, outcome.rejected) == (2, 2, 0)
    blob = gcp.results.get_blob(f"results/cohort-a.{attrs['objectGeneration']}.csv")
    assert blob is not None and blob.metadata["source"] == outcome.input_uri
    rows = list(csv.DictReader(io.StringIO(blob.download_as_text())))
    assert [r["status"] for r in rows] == ["scored", "scored"]

    [event] = gcp.done_events(1)
    assert event["status"] == "scored" and event["attrs"]["status"] == "scored"
    assert event["output_uri"] == f"gs://{gcp.results.name}/{blob.name}"


@needs_emulators
def test_duplicate_delivery_does_not_rewrite_the_result(gcp, healthy_answers):
    attrs = gcp.upload("incoming/dup.csv", make_csv([healthy_answers]))

    first = gcp.worker.handle(attrs)
    generation = gcp.results.get_blob(first.output_uri.split("/", 3)[3]).generation
    second = gcp.worker.handle(attrs)

    assert (first.status, second.status) == ("scored", "duplicate")
    assert second.output_uri == first.output_uri
    assert gcp.results.get_blob(first.output_uri.split("/", 3)[3]).generation == generation
    # The done event is sent both times, so a crash between write and publish can't lose it.
    assert sorted(e["status"] for e in gcp.done_events(2)) == ["duplicate", "scored"]


@needs_emulators
def test_reuploading_the_same_name_produces_a_new_result(gcp, healthy_answers, risky_answers):
    a = gcp.worker.handle(gcp.upload("incoming/weekly.csv", make_csv([healthy_answers])))
    b = gcp.worker.handle(gcp.upload("incoming/weekly.csv", make_csv([healthy_answers, risky_answers])))

    assert a.output_uri != b.output_uri
    assert (a.rows, b.rows) == (1, 2)


@needs_emulators
def test_stale_generation_fails_cleanly(gcp, healthy_answers):
    old = gcp.upload("incoming/edited.csv", make_csv([healthy_answers]))
    gcp.upload("incoming/edited.csv", make_csv([healthy_answers]))  # overwritten before we got to it

    outcome = gcp.worker.handle(old)

    assert outcome.status == "failed" and "no longer exists" in outcome.reason
    assert gcp.done_events(1)[0]["status"] == "failed"


@needs_emulators
def test_bad_files_fail_without_writing_a_result(gcp, healthy_answers):
    missing = gcp.worker.handle(gcp.upload("incoming/missing.csv", "age,sex\n50,male\n"))
    binary = gcp.upload("incoming/binary.csv", "")
    gcp.incoming.blob("incoming/binary.csv").upload_from_string(b"\xff\xfe\x00bad", content_type="text/csv")
    binary["objectGeneration"] = str(gcp.incoming.get_blob("incoming/binary.csv").generation)
    not_utf8 = gcp.worker.handle(binary)

    assert missing.status == "failed" and "missing columns" in missing.reason
    assert not_utf8.status == "failed"
    assert list(gcp.results.list_blobs()) == []


@needs_emulators
def test_utf8_bom_from_excel_is_accepted(gcp, healthy_answers):
    outcome = gcp.worker.handle(gcp.upload("incoming/excel.csv", "﻿" + make_csv([healthy_answers])))
    assert outcome.status == "scored" and outcome.scored == 1


@needs_emulators
def test_other_events_and_paths_are_ignored(gcp, healthy_answers):
    attrs = gcp.upload("incoming/cohort.csv", make_csv([healthy_answers]))

    assert gcp.worker.handle({**attrs, "eventType": "OBJECT_DELETE"}).status == "ignored"
    assert gcp.worker.handle({**attrs, "objectId": "elsewhere/cohort.csv"}).status == "ignored"
    assert gcp.worker.handle({**attrs, "objectId": "incoming/notes.txt"}).status == "ignored"
    assert list(gcp.results.list_blobs()) == []


@needs_emulators
def test_push_endpoint_acks_handled_messages(gcp, healthy_answers):
    attrs = gcp.upload("incoming/push.csv", make_csv([healthy_answers]))
    client = TestClient(create_push_app(gcp.worker))

    resp = client.post("/", json={"message": {"attributes": attrs, "messageId": "1"}, "subscription": "s"})

    assert resp.status_code == 204
    assert len(list(gcp.results.list_blobs(prefix="results/"))) == 1


# ---------- push endpoint status codes (no emulators) ----------


class _Raises:
    def __init__(self, exc):
        self.exc = exc

    def handle(self, attributes):
        raise self.exc


@pytest.mark.parametrize("exc", [gexc.ServiceUnavailable("down"), gexc.TooManyRequests("slow down"), TimeoutError()])
def test_push_endpoint_asks_for_a_retry_on_transient_errors(exc):
    client = TestClient(create_push_app(_Raises(exc)))
    resp = client.post("/", json={"message": {"attributes": {}, "messageId": "1"}})
    assert resp.status_code == 503


def test_push_endpoint_rejects_a_malformed_envelope():
    client = TestClient(create_push_app(_Raises(AssertionError("not called"))))
    assert client.post("/", json={"nope": 1}).status_code == 422
