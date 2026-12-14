output "translate_url" {
  description = "POST endpoint for the demo page and scripts"
  value       = "${aws_apigatewayv2_stage.default.invoke_url}translate"
}

output "function_name" {
  description = "Lambda function name (for logs: aws logs tail /aws/lambda/<name>)"
  value       = aws_lambda_function.live_api.function_name
}

output "review_queue_url" {
  description = "SQS queue holding requests flagged for human review"
  value       = aws_sqs_queue.review.url
}

output "prompt_version_parameter" {
  description = "SSM parameter holding the live prompt version"
  value       = aws_ssm_parameter.live_prompt_version.name
}
