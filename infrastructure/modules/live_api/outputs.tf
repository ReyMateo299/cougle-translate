output "api_url" {
  description = "Base URL of the live API; the demo page takes this"
  value       = trimsuffix(aws_apigatewayv2_stage.default.invoke_url, "/")
}

output "api_id" {
  description = "HTTP API id (CloudWatch dimension ApiId)"
  value       = aws_apigatewayv2_api.live.id
}

output "translate_function_name" {
  description = "Lambda behind POST /translate"
  value       = aws_lambda_function.translate.function_name
}

output "reviews_function_name" {
  description = "Lambda behind the review routes"
  value       = aws_lambda_function.reviews.function_name
}

output "review_table_name" {
  description = "DynamoDB table of review items"
  value       = aws_dynamodb_table.reviews.name
}

output "reviewer_passcode_parameter" {
  description = "SSM SecureString to set before reviewers can sign in"
  value       = aws_ssm_parameter.reviewer_passcode.name
}
