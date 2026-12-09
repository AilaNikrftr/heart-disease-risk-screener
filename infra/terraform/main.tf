# The same stack as backend/serverless/template.yaml (SAM), written as Terraform:
# HTTP API -> five Lambda functions (one container image) -> DynamoDB, with an
# SQS queue + dead-letter queue for batch scoring.

locals {
  # One entry per Lambda function. `access` picks its IAM policy below.
  functions = {
    create_screening = { route = "POST /screenings", access = "table_write" }
    get_screening    = { route = "GET /screenings/{id}", access = "table_read" }
    submit_batch     = { route = "POST /batches", access = "queue_send" }
    get_batch        = { route = "GET /batches/{id}", access = "table_read" }
    process_batch    = { route = null, access = "table_write_queue_consume" }
  }

  http_functions = { for k, f in local.functions : k => f if f.route != null }

  table_arns = [aws_dynamodb_table.screenings.arn, "${aws_dynamodb_table.screenings.arn}/index/*"]

  statements = {
    table_read = {
      Effect   = "Allow"
      Action   = ["dynamodb:GetItem", "dynamodb:Query", "dynamodb:BatchGetItem", "dynamodb:DescribeTable"]
      Resource = local.table_arns
    }
    table_write = {
      Effect   = "Allow"
      Action   = ["dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:BatchWriteItem"]
      Resource = local.table_arns
    }
    queue_send = {
      Effect   = "Allow"
      Action   = ["sqs:SendMessage", "sqs:GetQueueUrl"]
      Resource = [aws_sqs_queue.batch.arn]
    }
    queue_consume = {
      Effect   = "Allow"
      Action   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"]
      Resource = [aws_sqs_queue.batch.arn]
    }
  }

  policies = {
    table_read                = [local.statements.table_read]
    table_write               = [local.statements.table_write]
    queue_send                = [local.statements.queue_send]
    table_write_queue_consume = [local.statements.table_write, local.statements.queue_consume]
  }
}

# ---------------------------------------------------------------- storage

resource "aws_dynamodb_table" "screenings" {
  name         = "${var.name}-screenings"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "id"

  attribute {
    name = "id"
    type = "S"
  }

  attribute {
    name = "batch_id"
    type = "S"
  }

  global_secondary_index {
    name            = "batch_id-index"
    hash_key        = "batch_id"
    projection_type = "ALL"
  }

  point_in_time_recovery {
    enabled = true
  }

  server_side_encryption {
    enabled = true
  }
}

# ---------------------------------------------------------------- batch queue

resource "aws_sqs_queue" "batch_dlq" {
  name                      = "${var.name}-batch-dlq"
  message_retention_seconds = 1209600 # 14 days, the SQS maximum
  sqs_managed_sse_enabled   = true
}

resource "aws_sqs_queue" "batch" {
  name = "${var.name}-batch"
  # AWS recommends 6x the consumer's timeout so a message isn't handed to a
  # second worker while the first is still processing it.
  visibility_timeout_seconds = 6 * var.worker_timeout
  sqs_managed_sse_enabled    = true

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.batch_dlq.arn
    maxReceiveCount     = var.max_receive_count
  })
}

# ---------------------------------------------------------------- functions

resource "aws_iam_role" "fn" {
  for_each = local.functions
  name     = "${var.name}-${replace(each.key, "_", "-")}"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "fn" {
  for_each = local.functions
  name     = "data-access"
  role     = aws_iam_role.fn[each.key].id

  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = local.policies[each.value.access]
  })
}

resource "aws_iam_role_policy_attachment" "logs" {
  for_each   = local.functions
  role       = aws_iam_role.fn[each.key].name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_cloudwatch_log_group" "fn" {
  for_each          = local.functions
  name              = "/aws/lambda/${var.name}-${replace(each.key, "_", "-")}"
  retention_in_days = var.log_retention_days
}

resource "aws_lambda_function" "fn" {
  for_each      = local.functions
  function_name = "${var.name}-${replace(each.key, "_", "-")}"
  role          = aws_iam_role.fn[each.key].arn
  package_type  = "Image"
  image_uri     = var.image_uri
  architectures = ["x86_64"]
  timeout       = var.worker_timeout
  memory_size   = 1024

  image_config {
    command = ["serverless.handlers.${each.key}"]
  }

  environment {
    variables = {
      TABLE_NAME = aws_dynamodb_table.screenings.name
      QUEUE_URL  = aws_sqs_queue.batch.url
    }
  }

  # Create the log group first so Lambda doesn't make one with no retention.
  depends_on = [aws_cloudwatch_log_group.fn, aws_iam_role_policy_attachment.logs]
}

resource "aws_lambda_event_source_mapping" "batch" {
  event_source_arn        = aws_sqs_queue.batch.arn
  function_name           = aws_lambda_function.fn["process_batch"].arn
  batch_size              = 10
  function_response_types = ["ReportBatchItemFailures"]
}

# ---------------------------------------------------------------- HTTP API

resource "aws_apigatewayv2_api" "http" {
  name          = "${var.name}-api"
  protocol_type = "HTTP"
}

resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.http.id
  name        = "$default"
  auto_deploy = true
}

resource "aws_apigatewayv2_integration" "fn" {
  for_each               = local.http_functions
  api_id                 = aws_apigatewayv2_api.http.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.fn[each.key].invoke_arn
  payload_format_version = "2.0"
}

resource "aws_apigatewayv2_route" "fn" {
  for_each  = local.http_functions
  api_id    = aws_apigatewayv2_api.http.id
  route_key = each.value.route
  target    = "integrations/${aws_apigatewayv2_integration.fn[each.key].id}"
}

resource "aws_lambda_permission" "api" {
  for_each      = local.http_functions
  statement_id  = "AllowHttpApi"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.fn[each.key].function_name
  principal     = "apigateway.amazonaws.com"
  # Only this API, and only this function's own method and path
  # (path parameters like {id} become a wildcard).
  source_arn = "${aws_apigatewayv2_api.http.execution_arn}/*/${split(" ", each.value.route)[0]}${replace(split(" ", each.value.route)[1], "{id}", "*")}"
}
