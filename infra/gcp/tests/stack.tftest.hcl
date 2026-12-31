# Runs with `terraform test` against a mocked google provider: no credentials,
# nothing is created in a real project.

mock_provider "google" {
  mock_data "google_project" {
    defaults = {
      number = "123456789012"
    }
  }
  mock_data "google_storage_project_service_account" {
    defaults = {
      email_address = "service-123456789012@gs-project-accounts.iam.gserviceaccount.com"
    }
  }
  mock_resource "google_cloud_run_v2_service" {
    defaults = {
      uri = "https://screener-worker-abc123-pd.a.run.app"
    }
  }
  mock_resource "google_service_account" {
    defaults = {
      email = "screener-sa@test-project.iam.gserviceaccount.com"
    }
  }
  mock_resource "google_pubsub_topic" {
    defaults = {
      id = "projects/test-project/topics/mock"
    }
  }
}

variables {
  project_id = "test-project"
  image      = "northamerica-northeast2-docker.pkg.dev/test-project/screener/batch:test"
}

run "buckets_are_private" {
  command = plan

  assert {
    condition     = google_storage_bucket.incoming.public_access_prevention == "enforced" && google_storage_bucket.results.public_access_prevention == "enforced"
    error_message = "Both buckets must enforce public access prevention."
  }
  assert {
    condition     = google_storage_bucket.incoming.uniform_bucket_level_access && google_storage_bucket.results.uniform_bucket_level_access
    error_message = "Buckets must use uniform bucket-level access (IAM only, no ACLs)."
  }
  assert {
    condition     = one(one(google_storage_bucket.incoming.lifecycle_rule).condition).age == 30
    error_message = "Uploaded CSVs should be deleted after 30 days."
  }
}

run "only_finished_uploads_under_incoming_trigger_the_worker" {
  command = plan

  assert {
    condition     = one(google_storage_notification.uploads.event_types) == "OBJECT_FINALIZE"
    error_message = "Only OBJECT_FINALIZE events should be sent."
  }
  assert {
    condition     = google_storage_notification.uploads.object_name_prefix == "incoming/"
    error_message = "Notifications must be limited to the incoming/ prefix the worker handles."
  }
}

run "push_subscription_is_authenticated_and_dead_letters" {
  command = apply

  assert {
    condition     = google_pubsub_subscription.push.push_config[0].push_endpoint == google_cloud_run_v2_service.worker.uri
    error_message = "The push subscription must target the Cloud Run worker."
  }
  assert {
    condition     = google_pubsub_subscription.push.push_config[0].oidc_token[0].audience == google_cloud_run_v2_service.worker.uri
    error_message = "Push requests must carry an OIDC token for the worker URL."
  }
  assert {
    condition     = google_pubsub_subscription.push.dead_letter_policy[0].max_delivery_attempts == 5
    error_message = "Failed messages should be dead-lettered after 5 attempts."
  }
  assert {
    condition     = google_pubsub_topic_iam_member.agent_publishes_dead_letter.member == "serviceAccount:service-123456789012@gcp-sa-pubsub.iam.gserviceaccount.com"
    error_message = "The Pub/Sub service agent needs publisher on the dead-letter topic."
  }
  assert {
    condition     = google_cloud_run_v2_service.worker.template[0].timeout == "300s"
    error_message = "The Cloud Run timeout should match the ack deadline."
  }
}

run "worker_has_least_privilege" {
  command = plan

  assert {
    condition     = google_storage_bucket_iam_member.worker_writes_results.role == "roles/storage.objectCreator"
    error_message = "The worker may create results but not overwrite or delete them."
  }
  assert {
    condition     = google_storage_bucket_iam_member.worker_reads_incoming.role == "roles/storage.objectViewer"
    error_message = "The worker only needs read access to uploads."
  }
  assert {
    condition     = google_cloud_run_v2_service_iam_member.pusher_invokes_worker.member != "allUsers"
    error_message = "The worker must not be publicly invokable."
  }
}

run "rejects_bad_delivery_attempts" {
  command = plan

  variables {
    max_delivery_attempts = 3
  }

  expect_failures = [var.max_delivery_attempts]
}
