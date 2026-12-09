# `terraform test` with a mocked AWS provider: no credentials, nothing created.
# The mock fills in computed values (ARNs, URLs), so these checks cover the
# configuration itself: keys, limits, wiring and IAM scope.

# The provider validates ARN arguments, so computed ARNs get realistic shapes.
mock_provider "aws" {
  mock_resource "aws_iam_role" {
    defaults = {
      arn = "arn:aws:iam::123456789012:role/screener-mock"
    }
  }
  mock_resource "aws_dynamodb_table" {
    defaults = {
      arn = "arn:aws:dynamodb:ca-central-1:123456789012:table/screener-screenings"
    }
  }
  mock_resource "aws_sqs_queue" {
    defaults = {
      arn = "arn:aws:sqs:ca-central-1:123456789012:screener-mock"
      url = "https://sqs.ca-central-1.amazonaws.com/123456789012/screener-mock"
    }
  }
  mock_resource "aws_lambda_function" {
    defaults = {
      arn        = "arn:aws:lambda:ca-central-1:123456789012:function:screener-mock"
      invoke_arn = "arn:aws:apigateway:ca-central-1:lambda:path/2015-03-31/functions/arn:aws:lambda:ca-central-1:123456789012:function:screener-mock/invocations"
    }
  }
  mock_resource "aws_apigatewayv2_api" {
    defaults = {
      execution_arn = "arn:aws:execute-api:ca-central-1:123456789012:abc123"
    }
  }
}

variables {
  image_uri = "123456789012.dkr.ecr.ca-central-1.amazonaws.com/screener:test"
}

run "table_matches_the_handlers" {
  assert {
    condition     = aws_dynamodb_table.screenings.hash_key == "id"
    error_message = "Handlers read and write items by id."
  }
  assert {
    condition     = one(aws_dynamodb_table.screenings.global_secondary_index).name == "batch_id-index"
    error_message = "get_batch queries the batch_id-index GSI."
  }
  assert {
    condition     = aws_dynamodb_table.screenings.billing_mode == "PAY_PER_REQUEST"
    error_message = "On-demand billing: traffic is spiky and small."
  }
  assert {
    condition     = aws_dynamodb_table.screenings.point_in_time_recovery[0].enabled
    error_message = "Point-in-time recovery must be on."
  }
}

run "queue_has_a_dead_letter_queue_and_safe_visibility" {
  assert {
    condition     = aws_sqs_queue.batch.visibility_timeout_seconds == 6 * var.worker_timeout
    error_message = "Visibility timeout must be 6x the worker timeout."
  }
  assert {
    condition     = jsondecode(aws_sqs_queue.batch.redrive_policy).deadLetterTargetArn == aws_sqs_queue.batch_dlq.arn
    error_message = "Failed batch messages must go to the DLQ."
  }
  assert {
    condition     = jsondecode(aws_sqs_queue.batch.redrive_policy).maxReceiveCount == 3
    error_message = "Messages get 3 tries before the DLQ."
  }
  assert {
    condition     = contains(aws_lambda_event_source_mapping.batch.function_response_types, "ReportBatchItemFailures")
    error_message = "Partial batch failures must be reported so good messages aren't retried."
  }
}

run "visibility_follows_the_worker_timeout" {
  variables {
    worker_timeout = 60
  }
  assert {
    condition     = aws_sqs_queue.batch.visibility_timeout_seconds == 360
    error_message = "Visibility timeout must track worker_timeout."
  }
}

run "each_function_runs_its_own_handler" {
  assert {
    condition     = length(aws_lambda_function.fn) == 5
    error_message = "Five functions, as in the SAM template."
  }
  assert {
    condition = alltrue([
      for k, f in aws_lambda_function.fn : one(f.image_config[0].command) == "serverless.handlers.${k}"
    ])
    error_message = "Each function must override CMD with its own handler."
  }
  assert {
    condition     = alltrue([for f in aws_lambda_function.fn : f.image_uri == var.image_uri && f.package_type == "Image"])
    error_message = "All functions ship as the one container image."
  }
}

run "api_routes_match_the_sam_template" {
  assert {
    condition = toset([for r in aws_apigatewayv2_route.fn : r.route_key]) == toset([
      "POST /screenings", "GET /screenings/{id}", "POST /batches", "GET /batches/{id}",
    ])
    error_message = "Unexpected HTTP routes."
  }
  assert {
    condition     = !contains(keys(aws_apigatewayv2_route.fn), "process_batch")
    error_message = "The queue worker must not be reachable over HTTP."
  }
}

run "iam_is_least_privilege" {
  assert {
    condition = alltrue(flatten([
      for p in aws_iam_role_policy.fn : [for s in jsondecode(p.policy).Statement : [for a in s.Action : !strcontains(a, "*")]]
    ]))
    error_message = "No wildcard actions."
  }
  assert {
    condition = alltrue(flatten([
      for k in ["get_screening", "get_batch"] : [
        for s in jsondecode(aws_iam_role_policy.fn[k].policy).Statement : [
          for a in s.Action : !contains(["dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:BatchWriteItem", "dynamodb:DeleteItem"], a)
        ]
      ]
    ]))
    error_message = "Read-only functions must not be able to write."
  }
  assert {
    condition = toset(flatten([
      for s in jsondecode(aws_iam_role_policy.fn["submit_batch"].policy).Statement : s.Action
    ])) == toset(["sqs:SendMessage", "sqs:GetQueueUrl"])
    error_message = "submit_batch may only send to the queue."
  }
  assert {
    condition = contains(flatten([
      for s in jsondecode(aws_iam_role_policy.fn["process_batch"].policy).Statement : s.Action
    ]), "sqs:DeleteMessage")
    error_message = "The worker must be able to delete processed messages."
  }
  assert {
    condition     = !anytrue([for p in aws_iam_role_policy.fn : strcontains(p.policy, "dynamodb:DeleteItem")])
    error_message = "Nothing in the stack deletes screenings."
  }
}

run "api_can_only_invoke_its_own_routes" {
  assert {
    condition     = endswith(aws_lambda_permission.api["get_screening"].source_arn, "/*/GET/screenings/*")
    error_message = "The permission must be scoped to the function's method and path."
  }
}

run "rejects_an_image_that_is_not_in_ecr" {
  command = plan
  variables {
    image_uri = "docker.io/library/python:3.12"
  }
  expect_failures = [var.image_uri]
}

run "rejects_a_worker_timeout_sqs_cannot_cover" {
  command = plan
  variables {
    worker_timeout = 900
  }
  expect_failures = [var.worker_timeout]
}
