output "workflow_name" {
  description = "Glue workflow that runs ingest then clean (aws glue start-workflow-run --name <this>)"
  value       = aws_glue_workflow.emea.name
}

output "ingest_job_name" {
  description = "Glue job that downloads EMEA from OPUS"
  value       = aws_glue_job.ingest.name
}

output "clean_job_name" {
  description = "Glue job that cleans the EMEA TMX"
  value       = aws_glue_job.clean.name
}

output "role_arn" {
  description = "IAM role the Glue jobs run as"
  value       = aws_iam_role.glue.arn
}
