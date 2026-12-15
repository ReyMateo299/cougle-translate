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

output "api_url" {
  description = "Live API base URL; paste into ui/index.html (API settings)"
  value       = module.live_api.api_url
}

output "translate_function_name" {
  description = "Lambda behind POST /translate"
  value       = module.live_api.translate_function_name
}

output "reviews_function_name" {
  description = "Lambda behind the review routes"
  value       = module.live_api.reviews_function_name
}

output "review_table_name" {
  description = "DynamoDB table of review items"
  value       = module.live_api.review_table_name
}

output "reviewer_passcode_parameter" {
  description = "SSM SecureString to set before reviewers can sign in"
  value       = module.live_api.reviewer_passcode_parameter
}

output "memory_vector_bucket" {
  description = "S3 vector bucket of the translation memory (scripts/memory_retire.py --bucket)"
  value       = module.vector_store.vector_bucket_name
}

output "memory_index_name" {
  description = "Vector index of the translation memory (scripts/memory_retire.py --index)"
  value       = module.vector_store.index_name
}

output "memory_index_arn" {
  description = "ARN of the translation memory index"
  value       = module.vector_store.index_arn
}

output "alert_topic_arn" {
  description = "SNS topic for alerts"
  value       = module.monitoring.alert_topic_arn
}

output "dashboard_name" {
  description = "CloudWatch dashboard"
  value       = module.monitoring.dashboard_name
}
