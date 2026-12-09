terraform {
  # mock_provider in `terraform test` needs 1.7+.
  required_version = ">= 1.7"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      Project   = "heart-disease-risk-screener"
      ManagedBy = "terraform"
    }
  }
}
