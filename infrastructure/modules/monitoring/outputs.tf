output "alert_topic_arn" {
  description = "SNS topic every alert publishes to"
  value       = aws_sns_topic.alerts.arn
}

output "dashboard_name" {
  description = "CloudWatch dashboard for the live path"
  value       = aws_cloudwatch_dashboard.main.dashboard_name
}
