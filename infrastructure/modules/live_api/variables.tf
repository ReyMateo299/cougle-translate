# Every variable needs a description.

variable "project" {
  description = "Project name, used as the first element of every resource name"
  type        = string
}

variable "environment" {
  description = "Deployment environment (dev, staging, prod)"
  type        = string
}

variable "source_root" {
  description = "Path to the repository root; the Lambda package is built from api/, models/ and data/cleaner.py"
  type        = string
}

variable "data_bucket_name" {
  description = "Data bucket; every request is logged under log_prefix"
  type        = string
}

variable "data_bucket_arn" {
  description = "ARN of the data bucket"
  type        = string
}

variable "log_prefix" {
  description = "S3 prefix for request records (the feedback loop and monitoring data)"
  type        = string
  default     = "monitoring/requests/"
}

variable "decider_endpoint_name" {
  description = "SageMaker endpoint for Strands Decider (not deployed by this module). Requests go to human review while it is not running."
  type        = string
}

variable "initial_prompt_version" {
  description = "Live prompt version when the parameter is first created. Later switches go through the parameter, not Terraform."
  type        = string
  default     = "v1"
}

variable "allowed_origins" {
  description = "Browser origins allowed to call the API (CORS). The local demo page sends Origin: null."
  type        = list(string)
  default     = ["*"]
}

variable "log_retention_days" {
  description = "Days to keep Lambda logs"
  type        = number
  default     = 14
}
