# Batch scoring on Google Cloud:
#   upload CSV to gs://<incoming>/incoming/  ->  Cloud Storage notification  ->  Pub/Sub topic
#   -> push subscription (OIDC-authenticated)  ->  Cloud Run worker  ->  gs://<results>/results/
#   -> "done" events on a second topic. Messages that keep failing go to a dead-letter topic.

terraform {
  required_version = ">= 1.7"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

data "google_project" "this" {}

# Cloud Storage publishes notifications as its own service agent.
data "google_storage_project_service_account" "gcs" {}

locals {
  pubsub_agent = "serviceAccount:service-${data.google_project.this.number}@gcp-sa-pubsub.iam.gserviceaccount.com"
}

# ---------- buckets ----------

resource "google_storage_bucket" "incoming" {
  name                        = "${var.name}-incoming-${var.project_id}"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false

  lifecycle_rule {
    condition { age = var.incoming_retention_days }
    action { type = "Delete" }
  }
}

resource "google_storage_bucket" "results" {
  name                        = "${var.name}-results-${var.project_id}"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false

  versioning { enabled = true }
}

# ---------- Pub/Sub ----------

resource "google_pubsub_topic" "uploads" {
  name = "${var.name}-uploads"
}

resource "google_pubsub_topic" "done" {
  name = "${var.name}-done"
}

resource "google_pubsub_topic" "dead_letter" {
  name                       = "${var.name}-dead-letter"
  message_retention_duration = "604800s"
}

resource "google_pubsub_topic_iam_member" "gcs_publishes_uploads" {
  topic  = google_pubsub_topic.uploads.id
  role   = "roles/pubsub.publisher"
  member = "serviceAccount:${data.google_storage_project_service_account.gcs.email_address}"
}

resource "google_storage_notification" "uploads" {
  bucket             = google_storage_bucket.incoming.name
  topic              = google_pubsub_topic.uploads.id
  payload_format     = "JSON_API_V1"
  event_types        = ["OBJECT_FINALIZE"]
  object_name_prefix = "incoming/"
  depends_on         = [google_pubsub_topic_iam_member.gcs_publishes_uploads]
}

# Pub/Sub's own agent must be able to move failed messages to the dead-letter topic
# and ack them on the source subscription, or dead-lettering silently does nothing.
resource "google_pubsub_topic_iam_member" "agent_publishes_dead_letter" {
  topic  = google_pubsub_topic.dead_letter.id
  role   = "roles/pubsub.publisher"
  member = local.pubsub_agent
}

resource "google_pubsub_subscription_iam_member" "agent_subscribes_uploads" {
  subscription = google_pubsub_subscription.push.id
  role         = "roles/pubsub.subscriber"
  member       = local.pubsub_agent
}

# ---------- Cloud Run worker ----------

resource "google_service_account" "worker" {
  account_id   = "${var.name}-worker"
  display_name = "Screener batch worker (Cloud Run)"
}

resource "google_service_account" "pusher" {
  account_id   = "${var.name}-pusher"
  display_name = "Pub/Sub push identity for the batch worker"
}

resource "google_storage_bucket_iam_member" "worker_reads_incoming" {
  bucket = google_storage_bucket.incoming.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.worker.email}"
}

# objectCreator (not objectAdmin): the worker can add results but never overwrite or delete them.
resource "google_storage_bucket_iam_member" "worker_writes_results" {
  bucket = google_storage_bucket.results.name
  role   = "roles/storage.objectCreator"
  member = "serviceAccount:${google_service_account.worker.email}"
}

resource "google_pubsub_topic_iam_member" "worker_publishes_done" {
  topic  = google_pubsub_topic.done.id
  role   = "roles/pubsub.publisher"
  member = "serviceAccount:${google_service_account.worker.email}"
}

resource "google_cloud_run_v2_service" "worker" {
  name                = "${var.name}-worker"
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = false

  template {
    service_account                  = google_service_account.worker.email
    timeout                          = "${var.ack_deadline_seconds}s"
    max_instance_request_concurrency = 4

    scaling {
      min_instance_count = 0
      max_instance_count = var.max_instances
    }

    containers {
      image = var.image

      resources {
        limits = { cpu = "1", memory = "1Gi" }
      }

      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }
      env {
        name  = "RESULTS_BUCKET"
        value = google_storage_bucket.results.name
      }
      env {
        name  = "DONE_TOPIC"
        value = google_pubsub_topic.done.id
      }

      startup_probe {
        http_get { path = "/healthz" }
      }
    }
  }
}

# No allUsers here: only the push identity may invoke the worker.
resource "google_cloud_run_v2_service_iam_member" "pusher_invokes_worker" {
  name     = google_cloud_run_v2_service.worker.name
  location = google_cloud_run_v2_service.worker.location
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.pusher.email}"
}

resource "google_pubsub_subscription" "push" {
  name                 = "${var.name}-uploads-to-worker"
  topic                = google_pubsub_topic.uploads.id
  ack_deadline_seconds = var.ack_deadline_seconds

  push_config {
    push_endpoint = google_cloud_run_v2_service.worker.uri
    oidc_token {
      service_account_email = google_service_account.pusher.email
      audience              = google_cloud_run_v2_service.worker.uri
    }
  }

  retry_policy {
    minimum_backoff = "10s"
    maximum_backoff = "600s"
  }

  dead_letter_policy {
    dead_letter_topic     = google_pubsub_topic.dead_letter.id
    max_delivery_attempts = var.max_delivery_attempts
  }
}
