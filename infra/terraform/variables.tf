variable "region" {
  description = "AWS region to deploy into."
  type        = string
  default     = "ca-central-1"
}

variable "name" {
  description = "Prefix for every resource name."
  type        = string
  default     = "screener"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,30}$", var.name))
    error_message = "name must be 2-31 lowercase letters, digits or hyphens, starting with a letter."
  }
}

variable "image_uri" {
  description = "ECR image built from backend/serverless/Dockerfile, e.g. 123456789012.dkr.ecr.ca-central-1.amazonaws.com/screener:abc123."
  type        = string

  validation {
    condition     = can(regex("^[0-9]{12}\\.dkr\\.ecr\\.[a-z0-9-]+\\.amazonaws\\.com/[a-z0-9._/-]+(:[A-Za-z0-9._-]+|@sha256:[a-f0-9]{64})$", var.image_uri))
    error_message = "image_uri must be an ECR image URI with a tag or digest."
  }
}

variable "worker_timeout" {
  description = "Timeout in seconds for every function, including the SQS batch worker."
  type        = number
  default     = 30

  validation {
    condition     = var.worker_timeout >= 3 && var.worker_timeout <= 120
    error_message = "worker_timeout must be between 3 and 120 seconds."
  }
}

variable "max_receive_count" {
  description = "How many times a batch message is tried before it moves to the dead-letter queue."
  type        = number
  default     = 3
}

variable "log_retention_days" {
  description = "CloudWatch log retention for each function."
  type        = number
  default     = 14
}
