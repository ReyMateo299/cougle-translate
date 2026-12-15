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
  description = "Data bucket: request records go under log_prefix, labeled rows from reviews under labeled_prefix"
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

variable "labeled_prefix" {
  description = "S3 prefix for labeled rows written from reviewer decisions, in the decision service's JSONL format"
  type        = string
  default     = "labeled/human/"
}

variable "judge_api_url" {
  description = "Base URL of the decision service API (CloudFormation output ApiUrl of the decision-service stack). Empty: /translate uses the rule checks only."
  type        = string
  default     = ""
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
