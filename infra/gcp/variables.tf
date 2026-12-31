variable "project_id" {
  type        = string
  description = "Google Cloud project to deploy into."
}

variable "region" {
  type    = string
  default = "northamerica-northeast2" # Toronto
}

variable "name" {
  type    = string
  default = "screener"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,18}$", var.name))
    error_message = "name must be 3-19 lowercase letters, digits or dashes (it prefixes service account ids)."
  }
}

variable "image" {
  type        = string
  description = "Worker image built from backend/gcp/Dockerfile, e.g. northamerica-northeast2-docker.pkg.dev/<project>/screener/batch:<sha>."
}

variable "incoming_retention_days" {
  type    = number
  default = 30
}

variable "ack_deadline_seconds" {
  type    = number
  default = 300

  validation {
    condition     = var.ack_deadline_seconds >= 10 && var.ack_deadline_seconds <= 600
    error_message = "Pub/Sub ack deadlines must be between 10 and 600 seconds."
  }
}

variable "max_delivery_attempts" {
  type    = number
  default = 5

  validation {
    condition     = var.max_delivery_attempts >= 5 && var.max_delivery_attempts <= 100
    error_message = "Pub/Sub allows 5-100 delivery attempts before dead-lettering."
  }
}

variable "max_instances" {
  type    = number
  default = 3
}
