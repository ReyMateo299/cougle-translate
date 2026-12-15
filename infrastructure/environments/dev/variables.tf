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
  description = "Decision service base URL: the ApiUrl output of the cougle-translate-dev-decision-service CDK stack. Empty: /translate uses rule checks only."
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
