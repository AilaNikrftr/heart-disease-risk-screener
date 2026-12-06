"""Metrics, structured logs and traces for the API.

Each app gets its own Prometheus registry and OpenTelemetry tracer provider, so
tests (and several apps in one process) never share counters or spans.

- Prometheus: request count and latency per route template, screenings by risk
  band, and a model_loaded gauge, served at /metrics in the text format.
- Logs: one JSON object per line with a request id and the trace id, so a log
  line can be matched to its trace.
- Traces: a server span per request and a child span around model prediction.
  Set OTEL_TRACES_EXPORTER=console to print finished spans to stdout.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone

from fastapi import FastAPI, Request, Response
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor, SpanExporter
from opentelemetry.trace import SpanKind, Status, StatusCode
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Gauge, Histogram, generate_latest

SERVICE_NAME = "heart-risk-api"
REQUEST_ID_HEADER = "X-Request-ID"
# Accept a caller's request id only if it is short and plain, so it can't inject
# odd characters into logs.
_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

logger = logging.getLogger("screener")


class JsonFormatter(logging.Formatter):
    """Formats a record as a single JSON line with request and trace context."""

    EXTRA_FIELDS = ("method", "route", "path", "status", "duration_ms", "band")

    def format(self, record: logging.LogRecord) -> str:
        entry: dict = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        request_id = request_id_var.get()
        if request_id:
            entry["request_id"] = request_id
        ctx = trace.get_current_span().get_span_context()
        if ctx.is_valid:
            entry["trace_id"] = format(ctx.trace_id, "032x")
            entry["span_id"] = format(ctx.span_id, "016x")
        for field in self.EXTRA_FIELDS:
            if hasattr(record, field):
                entry[field] = getattr(record, field)
        if record.exc_info:
            entry["exc"] = self.formatException(record.exc_info)
        return json.dumps(entry)


class StdoutHandler(logging.StreamHandler):
    """Writes to whatever sys.stdout is at emit time (works with redirected or captured stdout)."""

    def __init__(self) -> None:
        super().__init__(sys.stdout)

    @property
    def stream(self):
        return sys.stdout

    @stream.setter
    def stream(self, _value) -> None:
        pass


def configure_logging(level: str | None = None) -> None:
    """Send the 'screener' logger to stdout as JSON (what a log collector expects)."""
    if not any(isinstance(h.formatter, JsonFormatter) for h in logger.handlers):
        handler = StdoutHandler()
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
    logger.setLevel(level or os.getenv("LOG_LEVEL", "INFO"))
    logger.propagate = False


class Metrics:
    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self.requests = Counter(
            "http_requests_total",
            "HTTP requests by method, route template and status code.",
            ["method", "route", "status"],
            registry=self.registry,
        )
        self.latency = Histogram(
            "http_request_duration_seconds",
            "HTTP request latency by method and route template.",
            ["method", "route"],
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5),
            registry=self.registry,
        )
        self.screenings = Counter(
            "screenings_created_total",
            "Screenings scored and stored, by risk band.",
            ["band"],
            registry=self.registry,
        )
        self.model_loaded = Gauge(
            "model_loaded", "1 if the risk model is loaded, else 0.", registry=self.registry
        )


def make_tracer_provider(exporter: SpanExporter | None = None) -> TracerProvider:
    provider = TracerProvider(resource=Resource.create({"service.name": SERVICE_NAME}))
    if exporter is None and os.getenv("OTEL_TRACES_EXPORTER", "").lower() == "console":
        exporter = ConsoleSpanExporter()
    if exporter is not None:
        provider.add_span_processor(SimpleSpanProcessor(exporter))
    return provider


def _route_template(request: Request) -> str:
    # Label by the route template (/api/screenings/{screening_id}), never the raw
    # path, so ids don't create a new time series per screening.
    route = request.scope.get("route")
    return getattr(route, "path", "unmatched")


def install(app: FastAPI, span_exporter: SpanExporter | None = None) -> None:
    """Attach metrics, JSON request logs and tracing to the app."""
    configure_logging()
    metrics = Metrics()
    provider = make_tracer_provider(span_exporter)
    app.state.metrics = metrics
    app.state.tracer_provider = provider
    tracer = provider.get_tracer(__name__)
    app.state.tracer = tracer

    @app.middleware("http")
    async def observe(request: Request, call_next) -> Response:
        incoming = request.headers.get(REQUEST_ID_HEADER, "")
        request_id = incoming if _VALID_REQUEST_ID.match(incoming) else uuid.uuid4().hex
        token = request_id_var.set(request_id)
        start = time.perf_counter()
        status_code = 500
        with tracer.start_as_current_span(f"{request.method} {request.url.path}", kind=SpanKind.SERVER) as span:
            span.set_attribute("http.request.method", request.method)
            span.set_attribute("url.path", request.url.path)
            span.set_attribute("request.id", request_id)
            try:
                response = await call_next(request)
                status_code = response.status_code
            except Exception:
                logger.exception("unhandled error", extra={"method": request.method, "path": request.url.path})
                span.set_status(Status(StatusCode.ERROR))
                raise
            finally:
                route = _route_template(request)
                elapsed = time.perf_counter() - start
                span.update_name(f"{request.method} {route}")
                span.set_attribute("http.route", route)
                span.set_attribute("http.response.status_code", status_code)
                if status_code >= 500:
                    span.set_status(Status(StatusCode.ERROR))
                if route != "/metrics":
                    metrics.requests.labels(request.method, route, str(status_code)).inc()
                    metrics.latency.labels(request.method, route).observe(elapsed)
                    logger.info(
                        "request",
                        extra={
                            "method": request.method,
                            "route": route,
                            "path": request.url.path,
                            "status": status_code,
                            "duration_ms": round(elapsed * 1000, 2),
                        },
                    )
                request_id_var.reset(token)
        response.headers[REQUEST_ID_HEADER] = request_id
        return response

    @app.get("/metrics", include_in_schema=False)
    def prometheus_metrics(request: Request) -> Response:
        metrics.model_loaded.set(1 if request.app.state.predictor is not None else 0)
        return Response(generate_latest(metrics.registry), media_type=CONTENT_TYPE_LATEST)


@contextmanager
def child_span(app: FastAPI, name: str, **attributes):
    """A span nested under the current request span (e.g. around model prediction)."""
    with app.state.tracer.start_as_current_span(name) as span:
        for key, value in attributes.items():
            span.set_attribute(key, value)
        yield span
