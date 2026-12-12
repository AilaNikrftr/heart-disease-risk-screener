"""Metrics, JSON logs and traces."""

from __future__ import annotations

import json
import logging

import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from prometheus_client.parser import text_string_to_metric_families

from app.main import create_app
from app.observability import JsonFormatter


def samples(client: TestClient) -> dict[tuple, float]:
    """Scrape /metrics and index every sample by (name, sorted labels)."""
    response = client.get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    out = {}
    for family in text_string_to_metric_families(response.text):
        for s in family.samples:
            out[(s.name, tuple(sorted(s.labels.items())))] = s.value
    return out


@pytest.fixture
def spans() -> InMemorySpanExporter:
    return InMemorySpanExporter()


@pytest.fixture
def traced_client(tmp_path, trained_model, spans):
    model_path, _ = trained_model
    app = create_app(model_path=model_path, database_url=f"sqlite:///{tmp_path / 't.db'}", span_exporter=spans)
    with TestClient(app) as c:
        yield c


def test_requests_are_counted_by_route_template(client, healthy_answers):
    created = client.post("/api/screenings", json=healthy_answers).json()
    client.get(f"/api/screenings/{created['id']}/fhir")
    client.get("/api/screenings/99999/fhir")

    m = samples(client)
    route = "/api/screenings/{screening_id}/fhir"
    assert m[("http_requests_total", (("method", "GET"), ("route", route), ("status", "200")))] == 1
    assert m[("http_requests_total", (("method", "GET"), ("route", route), ("status", "404")))] == 1
    # Raw ids never become label values.
    assert not any(f"/{created['id']}/" in str(labels) for (_, labels) in m)


def test_latency_histogram_records_each_request(client):
    for _ in range(3):
        client.get("/api/health")
    m = samples(client)
    key = ("http_request_duration_seconds_count", (("method", "GET"), ("route", "/api/health")))
    assert m[key] == 3


def test_screenings_counted_by_band(client, healthy_answers, risky_answers):
    bands = [client.post("/api/screenings", json=a).json()["band"] for a in (healthy_answers, risky_answers, risky_answers)]
    m = samples(client)
    for band in set(bands):
        assert m[("screenings_created_total", (("band", band),))] == bands.count(band)


def test_model_loaded_gauge(client, client_without_model):
    assert samples(client)[("model_loaded", ())] == 1
    assert samples(client_without_model)[("model_loaded", ())] == 0


def test_metrics_endpoint_does_not_count_itself(client):
    samples(client)
    m = samples(client)
    assert not any(labels and ("route", "/metrics") in labels for (_, labels) in m)


def test_each_app_has_its_own_registry(tmp_path, trained_model):
    model_path, _ = trained_model
    a = TestClient(create_app(model_path=model_path, database_url=f"sqlite:///{tmp_path / 'a.db'}"))
    b = TestClient(create_app(model_path=model_path, database_url=f"sqlite:///{tmp_path / 'b.db'}"))
    a.get("/api/health")
    key = ("http_requests_total", (("method", "GET"), ("route", "/api/health"), ("status", "200")))
    assert samples(a)[key] == 1
    assert key not in samples(b)


def test_request_id_is_generated_and_echoed(client):
    generated = client.get("/api/health").headers["X-Request-ID"]
    assert len(generated) == 32
    assert client.get("/api/health", headers={"X-Request-ID": "abc-123"}).headers["X-Request-ID"] == "abc-123"


def test_unsafe_request_id_is_replaced(client):
    returned = client.get("/api/health", headers={"X-Request-ID": 'bad"\nid'}).headers["X-Request-ID"]
    assert returned != 'bad"\nid' and len(returned) == 32


def test_request_logs_are_json_with_request_and_trace_ids(traced_client, healthy_answers, capsys):
    traced_client.post("/api/screenings", json=healthy_answers, headers={"X-Request-ID": "req-42"})
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    request_line = next(e for e in lines if e["msg"] == "request")
    assert request_line["request_id"] == "req-42"
    assert request_line["route"] == "/api/screenings"
    assert request_line["status"] == 201
    assert request_line["duration_ms"] >= 0
    assert len(request_line["trace_id"]) == 32
    scored = next(e for e in lines if e["msg"] == "screening scored")
    assert scored["trace_id"] == request_line["trace_id"]
    # Answers (health data) are never logged.
    assert "systolic_bp" not in json.dumps(lines)


def test_server_span_with_prediction_child(traced_client, spans, risky_answers):
    traced_client.post("/api/screenings", json=risky_answers)
    finished = {s.name: s for s in spans.get_finished_spans()}
    server = finished["POST /api/screenings"]
    predict = finished["model.predict"]
    assert predict.parent.span_id == server.context.span_id
    assert predict.context.trace_id == server.context.trace_id
    assert server.attributes["http.route"] == "/api/screenings"
    assert server.attributes["http.response.status_code"] == 201
    assert predict.attributes["risk.band"] in {"low", "moderate", "high"}
    assert server.resource.attributes["service.name"] == "heart-risk-api"


def test_server_errors_mark_the_span(tmp_path, spans):
    app = create_app(model_path=tmp_path / "none.joblib", database_url=f"sqlite:///{tmp_path / 'e.db'}", span_exporter=spans)

    @app.get("/boom")
    def boom():
        raise RuntimeError("boom")

    with TestClient(app, raise_server_exceptions=False) as c:
        assert c.get("/boom").status_code == 500
    span = next(s for s in spans.get_finished_spans() if s.name.endswith("/boom"))
    assert span.status.status_code.name == "ERROR"


def test_formatter_without_request_context():
    record = logging.LogRecord("screener", logging.WARNING, __file__, 1, "plain %s", ("message",), None)
    entry = json.loads(JsonFormatter().format(record))
    assert entry["msg"] == "plain message"
    assert entry["level"] == "WARNING"
    assert "request_id" not in entry and "trace_id" not in entry
