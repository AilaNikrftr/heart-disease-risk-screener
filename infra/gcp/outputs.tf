output "incoming_bucket" {
  value = google_storage_bucket.incoming.name
}

output "results_bucket" {
  value = google_storage_bucket.results.name
}

output "worker_url" {
  value = google_cloud_run_v2_service.worker.uri
}

output "done_topic" {
  value = google_pubsub_topic.done.id
}
