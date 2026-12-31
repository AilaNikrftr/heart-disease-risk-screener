"""Build Google Cloud clients. Locally and in CI they point at the emulators."""

from __future__ import annotations

import os

from google.auth.credentials import AnonymousCredentials
from google.cloud import pubsub_v1, storage


def storage_client(project: str) -> storage.Client:
    # google-cloud-storage reads STORAGE_EMULATOR_HOST itself; it just needs
    # credentials that don't go looking for a real Google account.
    if os.getenv("STORAGE_EMULATOR_HOST"):
        return storage.Client(project=project, credentials=AnonymousCredentials())
    return storage.Client(project=project)


def publisher_client() -> pubsub_v1.PublisherClient:
    # PUBSUB_EMULATOR_HOST is picked up by the client automatically.
    return pubsub_v1.PublisherClient()
