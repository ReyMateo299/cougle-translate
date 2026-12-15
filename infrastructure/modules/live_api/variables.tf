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
  description = "Base URL of the decision service API (CloudFormation output ApiUrl of the decision-service stack). Empty: every fresh machine translation requires human review."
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

# ── translation memory (modules/vector_store) ────────────────────────────────
variable "memory_enabled" {
  description = "Turn on the translation memory. A plain bool, known at plan time, because it decides whether the memory IAM policies exist."
  type        = bool
  default     = false
}

variable "memory_vector_bucket" {
  description = "S3 vector bucket of the translation memory"
  type        = string
  default     = ""
}

variable "memory_index_name" {
  description = "Vector index of the translation memory"
  type        = string
  default     = ""
}

variable "memory_index_arn" {
  description = "ARN of the translation memory index; the only resource the Lambdas may read or write vectors in"
  type        = string
  default     = ""
}

variable "embed_model_id" {
  description = "Bedrock embedding model for the translation memory"
  type        = string
  default     = "amazon.titan-embed-text-v2:0"
}

variable "embed_dimensions" {
  description = "Embedding size; must match the vector index dimension"
  type        = number
  default     = 512
}

# ── clinical NER (Amazon Comprehend Medical, models/ner/client.py) ───────────
variable "ner_enabled" {
  description = "Turn on pre-translation clinical NER (Amazon Comprehend Medical DetectEntitiesV2) for drug and dosage verification."
  type        = bool
  default     = false
}

variable "ner_min_score" {
  description = "Minimum Comprehend Medical confidence score (0-1) to keep an extracted clinical entity"
  type        = number
  default     = 0.5
}
