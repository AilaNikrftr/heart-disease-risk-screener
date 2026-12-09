output "api_url" {
  description = "Base URL of the HTTP API."
  value       = aws_apigatewayv2_stage.default.invoke_url
}

output "table_name" {
  value = aws_dynamodb_table.screenings.name
}

output "queue_url" {
  value = aws_sqs_queue.batch.url
}

output "dead_letter_queue_url" {
  value = aws_sqs_queue.batch_dlq.url
}
