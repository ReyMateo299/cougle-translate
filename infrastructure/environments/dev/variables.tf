variable "project" {
  description = "Project name, used as the first element of every resource name"
  type        = string
  default     = "cougle-translate"
}

variable "environment" {
  description = "Deployment environment (dev, staging, prod)"
  type        = string
  default     = "dev"
}

variable "aws_region" {
  description = "AWS region for all resources"
  type        = string
  default     = "us-east-1"
}

variable "judge_api_url" {
  description = "Decision service base URL: the ApiUrl output of the cougle-translate-dev-decision-service CDK stack. Empty: every fresh machine translation requires human review."
  type        = string
  default     = ""
}

variable "alert_email" {
  description = "Email for alerts (AWS sends a confirmation link first). Empty: no subscription."
  type        = string
  default     = ""
}

variable "decision_model_expected" {
  description = "Set true only during sessions when the GPU decision endpoint is up; otherwise the decision-service-unavailable alarm sends nothing (suppression rule)."
  type        = bool
  default     = false
}

variable "ner_enabled" {
  description = "Run Amazon Comprehend Medical clinical NER before translation for drug and dosage verification ($0.01 per 100-char unit, pay-per-request)."
  type        = bool
  default     = true
}

variable "prompt_versions" {
  description = "Prompt versions to alarm on by version (the PromptVersion the Lambda reports). Add each real version once the decision service promotes it. Leave out \"rules-only\" and \"memory-only\"."
  type        = list(string)
  default     = ["v2"]
}

variable "monitoring_alarm_period_seconds" {
  description = "Length of one by-version alarm period in seconds. 300 normally; 60 for a live demo so alarms fire fast."
  type        = number
  default     = 300
}

variable "monitoring_min_sentences" {
  description = "A by-version flag-rate alarm only judges a period with at least this many sentences. 30 normally; about 5 for a live demo."
  type        = number
  default     = 30
}

variable "vpc_cidr" {
  description = "CIDR block for the VPC"
  type        = string
  default     = "10.0.0.0/16"
}

variable "public_subnet_cidr" {
  description = "CIDR block for the public subnet"
  type        = string
  default     = "10.0.100.0/24"
}

variable "availability_zone" {
  description = "Availability Zone for the public subnet"
  type        = string
  default     = "us-east-1a"
}

variable "sagemaker_instance_type" {
  description = "Default kernel instance type for SageMaker Studio apps"
  type        = string
  default     = "ml.t3.medium"
}
