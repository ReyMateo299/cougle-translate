# Values other components read with `terraform output`.

# output "vpc_id" {
#   description = "ID of the VPC"
#   value       = module.vpc.vpc_id
# }

# output "public_subnet_id" {
#   description = "ID of the public subnet"
#   value       = module.vpc.public_subnet_id
# }

output "s3_bucket_name" {
  description = "Name of the data bucket"
  value       = module.storage.bucket_name
}

# output "ml_engineer_role_arn" {
#   description = "ARN of the MLEngineer role"
#   value       = module.iam.ml_engineer_role_arn
# }

# output "sagemaker_domain_id" {
#   description = "ID of the SageMaker Domain"
#   value       = module.sagemaker.domain_id
# }

output "emea_workflow_name" {
  description = "Glue workflow for EMEA data prep (ingest, then clean)"
  value       = module.glue.workflow_name
}

output "glue_job_names" {
  description = "Glue jobs in the EMEA workflow"
  value       = [module.glue.ingest_job_name, module.glue.clean_job_name]
}

output "translate_url" {
  description = "POST endpoint of the live API; paste into ui/index.html"
  value       = module.live_api.translate_url
}

output "live_api_function_name" {
  description = "Lambda function behind the live API"
  value       = module.live_api.function_name
}

output "review_queue_url" {
  description = "SQS queue of requests flagged for human review"
  value       = module.live_api.review_queue_url
}

output "prompt_version_parameter" {
  description = "SSM parameter holding the live prompt version"
  value       = module.live_api.prompt_version_parameter
}
