"""Lambda handlers against mocked AWS (moto): DynamoDB table, SQS queue, the
SQS -> worker hand-off and the S3 CSV export, with the same events API Gateway and SQS send."""

import csv
import io
import json
from urllib.parse import parse_qs, urlparse

import boto3
import pytest
from moto import mock_aws

from serverless import handlers


@pytest.fixture
def aws(monkeypatch, trained_model):
    model_path, _ = trained_model
    for key, value in {
        "AWS_DEFAULT_REGION": "ca-central-1",
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "TABLE_NAME": "screenings",
        "EXPORT_BUCKET": "screener-exports",
        "MODEL_PATH": str(model_path),
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(handlers, "_predictor", None)

    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="screenings",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": "id", "AttributeType": "S"},
                {"AttributeName": "batch_id", "AttributeType": "S"},
            ],
            KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": "batch_id-index",
                    "KeySchema": [{"AttributeName": "batch_id", "KeyType": "HASH"}],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
        )
        boto3.client("s3").create_bucket(
            Bucket="screener-exports", CreateBucketConfiguration={"LocationConstraint": "ca-central-1"}
        )
        queue_url = boto3.client("sqs").create_queue(QueueName="batch")["QueueUrl"]
        monkeypatch.setenv("QUEUE_URL", queue_url)
        yield queue_url


def http(body=None, path_id=None):
    event = {"body": json.dumps(body) if body is not None else None, "isBase64Encoded": False}
    if path_id is not None:
        event["pathParameters"] = {"id": path_id}
    return event


def body(response):
    return json.loads(response["body"])


def drain(queue_url):
    """Receive everything on the queue and shape it like the event SQS sends Lambda."""
    records = []
    sqs = boto3.client("sqs")
    while True:
        msgs = sqs.receive_message(QueueUrl=queue_url, MaxNumberOfMessages=10).get("Messages", [])
        if not msgs:
            return {"Records": records}
        records += [{"messageId": m["MessageId"], "body": m["Body"]} for m in msgs]
        for m in msgs:
            sqs.delete_message(QueueUrl=queue_url, ReceiptHandle=m["ReceiptHandle"])


def test_create_then_get_round_trips_through_dynamodb(aws, risky_answers):
    created = handlers.create_screening(http(risky_answers), None)
    assert created["statusCode"] == 201
    item = body(created)
    assert item["band"] == "high" and item["flagged"] is True

    fetched = handlers.get_screening(http(path_id=item["id"]), None)
    assert fetched["statusCode"] == 200
    stored = body(fetched)
    assert stored["score"] == item["score"]
    assert stored["answers"] == risky_answers  # Decimals converted back to plain numbers


def test_create_rejects_invalid_input(aws, healthy_answers):
    response = handlers.create_screening(http({**healthy_answers, "bmi": 250}), None)
    assert response["statusCode"] == 422
    assert body(response)["detail"][0]["loc"] == ["bmi"]
    assert handlers.create_screening({"body": "not json"}, None)["statusCode"] == 400


def test_get_missing_screening_is_404(aws):
    assert handlers.get_screening(http(path_id="nope"), None)["statusCode"] == 404


def test_batch_is_queued_scored_by_the_worker_and_queryable(aws, healthy_answers, risky_answers):
    profiles = [healthy_answers, risky_answers] * 6  # 12 profiles -> two SQS send batches
    submitted = handlers.submit_batch(http({"screenings": profiles}), None)
    assert submitted["statusCode"] == 202
    batch_id = body(submitted)["batch_id"]
    assert body(submitted)["queued"] == 12

    result = handlers.process_batch(drain(aws), None)
    assert result == {"batchItemFailures": []}

    batch = body(handlers.get_batch(http(path_id=batch_id), None))
    assert batch["completed"] == 12
    assert {r["band"] for r in batch["results"]} == {"low", "high"}


def test_batch_rejects_invalid_profiles_without_queueing_any(aws, healthy_answers):
    bad = {**healthy_answers, "systolic_bp": 80, "diastolic_bp": 90}
    response = handlers.submit_batch(http({"screenings": [healthy_answers, bad]}), None)
    assert response["statusCode"] == 422
    assert body(response)["detail"][0]["index"] == 1
    assert drain(aws)["Records"] == []


@pytest.mark.parametrize("payload", [{"screenings": []}, {"screenings": "x"}, {"wrong": 1}])
def test_batch_shape_is_checked(aws, payload):
    assert handlers.submit_batch(http(payload), None)["statusCode"] == 422


def test_worker_reports_only_the_failed_message(aws, healthy_answers):
    event = {
        "Records": [
            {"messageId": "ok", "body": json.dumps({"batch_id": "b1", "answers": healthy_answers})},
            {"messageId": "broken", "body": "{not json"},
            {"messageId": "invalid", "body": json.dumps({"batch_id": "b1", "answers": {"age": 5}})},
        ]
    }
    result = handlers.process_batch(event, None)
    assert result == {"batchItemFailures": [{"itemIdentifier": "broken"}, {"itemIdentifier": "invalid"}]}
    assert body(handlers.get_batch(http(path_id="b1"), None))["completed"] == 1


def scored_batch(aws, profiles):
    batch_id = body(handlers.submit_batch(http({"screenings": profiles}), None))["batch_id"]
    handlers.process_batch(drain(aws), None)
    return batch_id


def test_export_writes_encrypted_csv_to_s3(aws, healthy_answers, risky_answers):
    batch_id = scored_batch(aws, [healthy_answers, risky_answers, healthy_answers])

    response = handlers.export_batch(http(path_id=batch_id), None)
    assert response["statusCode"] == 201
    export = body(response)
    assert export["rows"] == 3
    assert export["key"].startswith(f"exports/{batch_id}/") and export["key"].endswith(".csv")

    obj = boto3.client("s3").get_object(Bucket="screener-exports", Key=export["key"])
    assert obj["ServerSideEncryption"] == "AES256"
    assert obj["ContentType"] == "text/csv"
    assert obj["Metadata"] == {"batch-id": batch_id, "rows": "3"}

    rows = list(csv.DictReader(io.StringIO(obj["Body"].read().decode())))
    assert len(rows) == 3
    assert sorted(r["band"] for r in rows) == ["high", "low", "low"]
    assert {"id", "score", "flagged", "top_factors", "age", "bmi"} <= set(rows[0])
    high = next(r for r in rows if r["band"] == "high")
    assert "(+" in high["top_factors"]  # e.g. "Age (+0.84); Systolic blood pressure (+0.4)"


def test_export_returns_a_short_lived_presigned_link(aws, healthy_answers):
    batch_id = scored_batch(aws, [healthy_answers])
    export = body(handlers.export_batch(http(path_id=batch_id), None))

    url = urlparse(export["url"])
    query = parse_qs(url.query)
    assert export["expires_in"] == handlers.EXPORT_URL_SECONDS == 900
    assert query["X-Amz-Expires"] == ["900"]
    assert "X-Amz-Signature" in query
    assert export["key"] in url.path
    assert query["response-content-disposition"] == [f'attachment; filename="batch-{batch_id}.csv"']


def test_export_of_unknown_or_empty_batch_is_404(aws):
    assert handlers.export_batch(http(path_id="nope"), None)["statusCode"] == 404
    assert boto3.client("s3").list_objects_v2(Bucket="screener-exports").get("KeyCount") == 0


def test_batch_results_follow_dynamodb_pagination(aws, healthy_answers, monkeypatch):
    batch_id = scored_batch(aws, [healthy_answers] * 4)
    real_table = handlers.table()

    class PagedTable:
        """Return one item per query page, the way DynamoDB does when a page hits 1 MB."""

        def query(self, **kwargs):
            return real_table.query(**kwargs, Limit=1)

    monkeypatch.setattr(handlers, "table", lambda: PagedTable())
    assert body(handlers.get_batch(http(path_id=batch_id), None))["completed"] == 4
    assert body(handlers.export_batch(http(path_id=batch_id), None))["rows"] == 4
