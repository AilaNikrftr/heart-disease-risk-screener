"""Cloud Run entry point: Pub/Sub push subscription -> BatchWorker.

Pub/Sub treats 2xx as "ack" and anything else as "retry later" (with the
subscription's backoff, then the dead-letter topic). So: 204 when the event is
handled or can never succeed, 503 when it might succeed on a retry.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from fastapi import FastAPI, Request, Response
from google.api_core import exceptions as gexc
from pydantic import BaseModel

from app.main import DEFAULT_MODEL
from app.predictor import Predictor

from .clients import publisher_client, storage_client
from .worker import BatchWorker

log = logging.getLogger(__name__)

TRANSIENT = (
    gexc.ServiceUnavailable,
    gexc.InternalServerError,
    gexc.TooManyRequests,
    gexc.DeadlineExceeded,
    gexc.BadGateway,
    TimeoutError,
    ConnectionError,
)


class PushMessage(BaseModel):
    attributes: dict[str, str] = {}
    messageId: str = ""


class PushEnvelope(BaseModel):
    message: PushMessage
    subscription: str = ""


def create_push_app(worker: BatchWorker | None = None) -> FastAPI:
    app = FastAPI(title="Screener batch worker")

    if worker is None:
        project = os.environ["GOOGLE_CLOUD_PROJECT"]
        worker = BatchWorker(
            storage_client(project),
            publisher_client(),
            Predictor(Path(os.getenv("MODEL_PATH", DEFAULT_MODEL))),
            results_bucket=os.environ["RESULTS_BUCKET"],
            done_topic=os.environ["DONE_TOPIC"],
        )
    app.state.worker = worker

    @app.post("/", status_code=204)
    def push(envelope: PushEnvelope, request: Request) -> Response:
        try:
            outcome = request.app.state.worker.handle(envelope.message.attributes)
        except TRANSIENT as exc:
            log.warning("transient failure on message %s: %s", envelope.message.messageId, exc)
            return Response(status_code=503)
        log.info("message %s -> %s %s", envelope.message.messageId, outcome.status, outcome.input_uri)
        return Response(status_code=204)

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok"}

    return app
