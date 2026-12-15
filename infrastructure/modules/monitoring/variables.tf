# Every variable needs a description.

variable "project" {
  description = "Project name, used as the first element of every resource name"
  type        = string
}

variable "environment" {
  description = "Deployment environment (dev, staging, prod)"
  type        = string
}

variable "api_id" {
  description = "HTTP API id of the live API"
  type        = string
}

variable "translate_function_name" {
  description = "Lambda behind POST /translate"
  type        = string
}

variable "reviews_function_name" {
  description = "Lambda behind the review routes"
  type        = string
}

variable "glue_job_names" {
  description = "Glue jobs whose failures alert (EMEA ingest and clean)"
  type        = list(string)
}

variable "alert_email" {
  description = "Email subscribed to the alert topic. Empty: no subscription (alarms still change state). AWS emails a confirmation link first."
  type        = string
  default     = ""
}

variable "decision_model_expected" {
  description = "Suppression rule: true only during sessions when the GPU endpoint is meant to be up. While false, the judge-unavailable alarm still tracks state but sends nothing, because the endpoint is off by design."
  type        = bool
  default     = false
}

variable "metrics_namespace" {
  description = "Namespace of the live API's custom metrics"
  type        = string
  default     = "COUGleTranslate/Live"
}
